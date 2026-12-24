"""Stable subject identities. Claim IDs and evidence receipts have a separate lifetime."""
from .. import public_names
from . import extraction
from .claims import alias_key, digest


def term_id(kind, name):
    pair = public_names.pair(name)
    english = pair.english if pair else public_names.display(name)
    return digest(["reviewed-term-1", kind, alias_key(english)])


def claim_tag(claim):
    tag = claim.get("ontology")
    if isinstance(tag, dict) and claim["kind"] in ("interest", "experience"):
        status, normalized = extraction._annotation([dict(tag, id=1)], claim)
        if status == "proposed":
            return normalized


def decision_for(claim, eligibility):
    entry = eligibility.get(claim.get("draft_key", claim["id"]), {})
    decisions = entry.get("decisions", [])
    return decisions[0] if len(decisions) == 1 else {}


class TermInventory:
    """Resolve exact, typed aliases only within the claims permitted for this view."""

    def __init__(self, claims, eligibility, *, names=None):
        self.aliases = public_names.Index()
        self.subjects = {}
        for claim in claims:
            tag = claim_tag(claim)
            if not tag:
                continue
            decision = decision_for(claim, eligibility)
            kind, subject = tag["type"], tag["term"]
            heading = decision.get("memory_term") or subject
            self.subjects[claim["id"]] = kind, subject, heading, tag["action"]
            for value in (subject, heading):
                self.aliases.add(kind, public_names.pair(value))
            # A structured translation must actually name this proposition.
            # Free-text claim labels and citations cannot introduce aliases.
            name = (names or {}).get(claim["id"])
            proposed = decision.get("subject")
            if isinstance(proposed, dict) and set(proposed) == {"english", "original"}:
                translated = public_names.pair(proposed)
                self._add_translation(kind, subject, translated)
            self._add_translation(kind, subject, name)

    def _add_translation(self, kind, subject, name):
        if name and public_names.key(subject) in {public_names.key(v) for v in name.variants()}:
            self.aliases.add(kind, name)

    def _resolve(self, kind, value):
        label = public_names.display(value)
        # A structured Latin/Latin translation may not be parseable from display.
        explicit = public_names.pair(value)
        matches = self.aliases.names.get((kind, public_names.key(label)), {})
        if not matches:
            return term_id(kind, value), label
        if len(matches) > 1 and not explicit:
            return None, label
        name = explicit or next(iter(matches.values()))
        if self.aliases.ambiguous(kind, name.english):
            # Two namesakes can share a spelling. Only the complete attested
            # pair (or an unambiguous original) identifies a particular one.
            identifier = digest(["reviewed-term-pair-1", kind, public_names.key(name.english),
                                 public_names.key(name.original)])
        else:
            identifier = term_id(kind, name.english)
        return identifier, name.display

    def coordinates(self, claim):
        stored = self.subjects.get(claim["id"])
        if not stored:
            return {}
        kind, _, heading, action = stored
        identifier, label = self._resolve(kind, heading)
        if not identifier:
            return {}
        return dict(term_id=identifier, term_label=label, term_action=action)

    def ambiguous_subject(self, claim):
        stored = self.subjects.get(claim["id"])
        return bool(stored and self.aliases.ambiguous(stored[0], stored[1]))

    def subject_id(self, claim):
        """Scoped child subject, independent of an optional franchise heading."""
        stored = self.subjects.get(claim["id"])
        if stored:
            kind, subject, _, _ = stored
            return self._resolve(kind, subject)[0]


def term_identity(claim, *, name=None, decision=None):
    """Single-claim coordinates when no broader permitted inventory is available."""
    key = claim.get("draft_key", claim["id"])
    eligibility = {key: dict(decisions=[decision])} if decision else {}
    return TermInventory([claim], eligibility, names={claim["id"]: name}).coordinates(claim)


def proposition_id(claim, decision, *, inventory=None):
    """Leave archived IDs intact. New non-card claims include their verified scope."""
    if not decision.get("memory_term"):
        return None
    tag = claim_tag(claim)
    if not tag:
        return None
    subject = inventory.subject_id(claim) if inventory else term_id(tag["type"], tag["term"])
    if not subject:
        # A bare ambiguous name has no reusable cross-report edit identity.
        return "K" + digest(["unresolved-memory-claim-1", claim])[:32]
    parts = ["memory-proposition-1", subject, tag["relationship"], tag["action"]]
    if (tag["type"] in {"person", "group"} and tag["domain"] == "Music" and
            decision.get("list_class") in {"performer", "composer", "performer_composer"}):
        parts.append(decision["list_class"])
    return "K" + digest(parts)[:32]


def entries(claims):
    """Index each typed subject once and retain each child row and its original witnesses."""
    result = {}
    for claim in claims:
        identity = claim.get("term_id")
        key = ("term", identity) if identity else ("claim", claim["id"])
        label = claim.get("term_label") or claim["label"]
        group = result.setdefault(key, dict(term_id=identity, term_label=label, claims=[]))
        if identity and public_names.pair(label) and not public_names.pair(group["term_label"]):
            group["term_label"] = label
        group["claims"].append(claim)
    return list(result.values())


def report_index(claims, eligibility):
    """Store the unique subject headings with references into the signed claim/evidence ledger."""
    inventory = TermInventory(claims, eligibility)
    rows = [dict(id=c["id"], label=c["label"], **inventory.coordinates(c)) for c in claims]
    return [dict(term_id=t["term_id"], term_label=t["term_label"], claim_ids=[c["id"] for c in t["claims"]])
            for t in entries(rows)]
