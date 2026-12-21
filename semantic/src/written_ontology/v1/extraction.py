"""Add structure to an existing evidence review, downstream of open discovery.

Sol proposes names. Only the trusted caller knows persistent term IDs, private
evidence IDs, reviewer decisions, grants or the person whose record is involved.
"""

from collections import Counter, defaultdict
from dataclasses import asdict

from ..sol_contract import DISCOVERY_POLICY
from ..public_names import GUIDANCE as NAME_GUIDANCE
from .catalogue import ACTIONS, DOMAINS, RELATIONSHIPS, TYPES, VERSION
from .claims import Evidence, Packet, Proposition, digest, require_text

# Keep the replay format stable while versioning the guidance on new receipts.
FORMAT = f"written-extraction-{VERSION}-1"
POLICY = f"{FORMAT}/{DISCOVERY_POLICY}"
_FIELDS = ("term", "type", "domain", "parent", "relationship", "action", "basis")
_BASIS = ("reported", "observed", "inferred")
_DOMAINS = {name.casefold(): name for name in DOMAINS}

# Keep discovery open. These boundaries describe distinctions, never a menu
# of candidates. Image readers still record concrete observations verbatim.
COMPOSITION_GUIDANCE = """Start with the simplest informative subject the evidence supports.
Preserve names and established units intact. For EVERY additional qualifier,
remove it in turn. Which citation supports that specific distinction? One weak
or indirect clue can suffice. General engagement and incidental presentation
details alone cannot support a modifier. Keep only independently useful
distinctions, leaving the rest in evidence. Assess a simpler subject separately
on its own citations. Never manufacture parent support. Preserve uncertain
niche hypotheses for verification. Missing coverage is unknown."""

REVIEW_TARGET = """Correct composite labels before assessing confidence. Keep incidental
format, setting and episode details in evidence. Separate linked entities and
their roles, including a creator and the works credited to them. Keep one
supported target per claim. Preserve other links in the reason. Verify every
changed target against the original observations. Do not transfer support or
presume interest in every component."""

SUBJECT_GUIDANCE = """Name the pursuit or subject indicated by the evidence.
If changing the exercise, equipment, lesson, setting or task step leaves the same
pursuit, keep those details in the reason and citations. For playing an instrument
keep the instrument, for language learning keep the language, for sport keep the
discipline. Group recipe variants under cooking or baking. Preserve distinctive
one-offs, named subjects and genuine niche pursuits even from one indirect clue.
If only an incidental feature is supported, preserve the observation without
inventing a broader interest.\n""" + COMPOSITION_GUIDANCE

# No example interests, aliases, previous profiles, quotas or domain menu.
GUIDANCE = f"""Written {FORMAT}. Decide support first. Then annotate retained candidates,
including ones without questions. Never drop, broaden or merge a choice because it is
unfamiliar, rare, unclassified or hard to ask about. Preserve surprising links across
sources when the cited context supports them.

Test the exact relationship. In the reason, name the strongest plausible alternative
and what favors the claim or leaves it open. One attributable action can establish a
past experience. Keep a plausible but uncertain attempt tentative. Watching others
does not establish participation. Participation alone does not establish enjoyment.
Evaluate each action and preference separately, even with the same citations.

Reject task details and incidental features with no supporting evidence of interest.
A single exposure can support a question. Keep uncertainty in the evidence roles.
Never require a deliberate choice or recurrence to ask. Preserve useful
subordinate details in the reason and citations without inventing a new interest.
Complementary clues to one episode can clarify what happened. Only independent
episodes establish recurrence. Repetition alone cannot resolve an ambiguous motive.

{SUBJECT_GUIDANCE}
Use the same reusable subject in the corrected claim and its term. Independently
chosen pursuits may share evidence. Never split a single pursuit into tasks or
infer a preference for its tools from use alone. Treat studying a language as an
activity. A concept should stand on its own beyond the specific item. Keep a
narrower specialty only when evidence distinguishes it from the parent.
In annotations use id = local candidate_id. Give one entry for each retained candidate
using its reviewed wording and evidence, including each member of a merge.
{NAME_GUIDANCE}
Apply this to terms, parents and corrected claim labels. Use the same spelling
throughout the review. Keep separate relationships to a work distinct.
Use empty strings for unresolved fields. A plausible category is never extra evidence.
type can be {', '.join(TYPES)}. domain is a broad field if clear.
parent is optional and only for a genuine broader category. Do not substitute it for term.
relationship can be {', '.join(RELATIONSHIPS)} or pet_ownership.
Only experience has an action ({', '.join(k + ' ' + '/'.join(v) for k, v in ACTIONS.items())}).
basis is reported for the person's own statement, observed for a directly recorded act,
or inferred for an interpretation. A model's description alone is never self-report."""


def extend(schema):
    """Extend a strict review schema without mutating the shared request or cache key."""
    fields = {"id": {"type": "integer"}, **{k: {"type": "string"} for k in _FIELDS}}
    item = dict(type="object", properties=fields, required=list(fields), additionalProperties=False)
    return dict(schema,
                properties={**schema["properties"], "annotations": dict(type="array", items=item)},
                required=[*schema["required"], "annotations"])


def _annotation(rows, claim):
    # An optional tag can be unusable without invalidating the underlying claim.
    if not rows:
        return "missing", None
    if len(rows) != 1:
        return "ambiguous", None
    row = rows[0]
    if set(row) != {"id", *_FIELDS} or any(not isinstance(row[k], str) for k in _FIELDS):
        return "malformed", None
    hint = {k: row[k].strip() for k in _FIELDS}
    for k in ("type", "relationship", "action", "basis"):
        hint[k] = hint[k].casefold()
    kind, rel, action = hint["type"], hint["relationship"], hint["action"]
    if not hint["term"] or kind not in TYPES or rel not in (*RELATIONSHIPS, "pet_ownership"):
        return "open", hint
    if hint["basis"] not in _BASIS:
        return "open", hint
    if (rel == "experience" and action not in ACTIONS.get(kind, ())) or (
        rel != "experience" and action
    ) or (rel == "pet_ownership" and kind != "object"):
        return "incompatible", hint
    if rel != claim["kind"]:
        # Legacy pattern/interest/experience labels cannot establish a new
        # relationship (e.g. Dislike or Intention) by annotation alone.
        return "review_relationship", hint
    return "proposed", hint


def panel(cards, candidates, verified, trail, annotations, *, model):
    """Bind local proposal numbers only AFTER the ordinary evidence audit.

    Use each candidate's narrowed evidence before synonym unions. Model annotations
    have no citation, confidence, term ID, parent edge or verification authority.
    """
    require_text(model)
    if set(trail) != set(candidates) or not verified.keys() <= candidates.keys():
        raise ValueError("Inconsistent review inventory")
    inputs = [{k: card.get(k) for k in Evidence.__dataclass_fields__} for card in cards]
    ids = [r["id"] for r in inputs]
    if len(set(ids)) != len(ids):
        raise ValueError("Ambiguous review evidence")
    supplied = set(ids)
    grouped = defaultdict(list)
    ignored = 0
    for annotation in annotations if isinstance(annotations, list) else ():
        key = annotation.get("id") if isinstance(annotation, dict) else None
        if type(key) is not int or not 1 <= key <= len(candidates):
            ignored += 1
        else:
            grouped[key].append(annotation)

    items = {}
    for number, (key, original) in enumerate(candidates.items(), 1):
        target = trail[key]["target"]
        if key not in verified:
            if target is not None:
                raise ValueError("Missing reviewed candidate")
            ignored += len(grouped[number])
            items[key] = dict(status="rejected", target=None)
            continue
        claim = verified[key]
        cited = claim["ids"]
        if (target not in verified or not cited or len(set(cited)) != len(cited)
                or not set(cited) <= set(original["ids"]) <= supplied
                or claim["confidence"] not in ("supported", "tentative")
                or (claim["confidence"] == "supported" and original["confidence"] != "supported")):
            raise ValueError("Invalid reviewed support")
        status, hint = _annotation(grouped[number], claim)
        items[key] = dict(status=status, annotation=hint, claim=claim, target=target)

    # The old review can merge two "experience" rows despite different actions.
    # Keep both proposals for inspection and decline to bind the disputed group.
    meanings = defaultdict(set)
    for item in items.values():
        if item["status"] == "proposed":
            meanings[item["target"]].add(tuple(item["annotation"][k]
                                               for k in ("type", "relationship", "action")))
    for item in items.values():
        if item["status"] == "proposed" and len(meanings[item["target"]]) > 1:
            item["status"] = "merge_conflict"
    return dict(model=model, evidence_ids=ids, evidence_sha256=digest(inputs),
                candidates_sha256=digest(candidates), items=items, ignored=ignored)


def bundle(panels, covered, duplicates):
    """Account for every original candidate including exact pre-review duplicates."""
    seen = set()
    counts = Counter()
    for p in panels:
        if seen.intersection(p["items"]):
            raise ValueError("Overlapping review panels")
        seen.update(p["items"])
        counts.update(item["status"] for item in p["items"].values())
    if (seen.intersection(duplicates) or seen.union(duplicates) != set(covered)
            or len(set(duplicates)) != len(duplicates)):
        raise ValueError("Incomplete review panels")
    return dict(format=FORMAT, ontology=VERSION, panels=panels, duplicates=sorted(duplicates),
                counts=dict(counts), ignored=sum(p["ignored"] for p in panels),
                panels_sha256=digest(panels))


def replay_panel(reviewed, *, model, cards, candidates, verified, trail):
    """Recheck one normalized response against this exact, independently reviewed request.

    A recorded status alone cannot authorize a hint. Recompute compatibility and
    merge conflicts from the narrowed claims. Never adopt an alias's annotation
    for a missing or disputed representative.
    """
    items = reviewed["items"]
    if items.keys() != candidates.keys():
        raise ValueError("Mismatched extraction candidates")
    rows = []
    for number, key in enumerate(candidates, 1):
        hint = items[key].get("annotation")
        if hint is not None:
            if not isinstance(hint, dict) or hint.keys() != set(_FIELDS):
                raise ValueError("Invalid extraction fields")
            rows.append(dict(hint, id=number))
    checked = panel(cards, candidates, verified, trail, rows, model=model)
    # Raw invalid entries were intentionally discarded. Preserve their audit
    # counts and diagnostics only where replay found no annotation at all.
    if type(reviewed["ignored"]) is not int or reviewed["ignored"] < 0:
        raise ValueError("Invalid extraction counts")
    checked["ignored"] = reviewed["ignored"]
    for key, item in checked["items"].items():
        status = items[key]["status"]
        if item["status"] == "missing" and status in ("ambiguous", "malformed"):
            item["status"] = status
    if reviewed != checked:
        raise ValueError("Changed extraction panel")
    return {k: item["annotation"] for k, item in checked["items"].items()
            if item["target"] == k and item["status"] == "proposed"}


def replay_bundle(snapshot, *, proof_sha256, model, candidates, verified, trail, permitted_rows):
    """Validate a whole snapshot before exposing any canonical hints or matching terms."""
    panels = snapshot["panels"]
    duplicates = snapshot["duplicates"]
    expected = bundle(panels, candidates, duplicates)
    if (snapshot != dict(expected, proof_sha256=proof_sha256) or not proof_sha256
            or set(trail) != set(candidates) or not verified.keys() <= candidates.keys()
            or set(duplicates).intersection(verified)):
        raise ValueError("Mismatched extraction snapshot")
    if duplicates:
        def signature(claim):
            return digest(dict(claim, ids=sorted(claim["ids"])))
        skipped = set(duplicates)
        originals = {signature(c) for k, c in candidates.items() if k not in skipped}
        if any(trail[k]["target"] is not None or signature(candidates[k]) not in originals
               for k in skipped):
            raise ValueError("Changed duplicate inventory")
    hints = {}
    for p in panels:
        keys = p["items"]
        original = {k: candidates[k] for k in keys}
        ids = p["evidence_ids"]
        if set(ids) != {i for c in original.values() for i in c["ids"]} or any(
                i not in permitted_rows for i in ids):
            raise ValueError("Changed extraction evidence")
        hints.update(replay_panel(p, model=model, cards=[permitted_rows[i] for i in ids],
                                  candidates=original, verified={k: verified[k] for k in keys if k in verified},
                                  trail={k: trail[k] for k in keys}))
    return hints


def resolve(store, packet: Packet, reviewed):
    """Propose local matches without writes. Unknowns remain private and inspectable."""
    if (store.synthetic != packet.synthetic or packet.model != reviewed["model"]
            or reviewed["evidence_ids"] != [r.id for r in packet.records]
            or reviewed["evidence_sha256"] != digest([asdict(row) for row in packet.records])):
        raise ValueError("Wrong review packet")
    result = {}
    for key, item in reviewed["items"].items():
        if item["status"] == "rejected":
            continue
        packet.cited(item["claim"]["ids"])
        hint = item["annotation"]
        status = item["status"]
        candidates = []
        if status == "proposed":
            candidates = store.candidates(hint["term"], owner=packet.owner)
            if not candidates:
                status = "novel"
            elif len(candidates) > 1:
                status = "collision"
            elif store.term(candidates[0])["kind"] != hint["type"]:
                status = "type_conflict"
            else:
                status = "matched"
        result[key] = dict(item, resolution=status, candidates=candidates,
                           domain=_DOMAINS.get(hint["domain"].casefold()) if hint else None)
    return result


def resolve_bundle(store, owner, snapshot, *, proof_sha256, model, candidates, verified, trail,
                   permitted_rows, allowed_sources):
    """Recheck against the caller's authenticated input and independently replayed review.

    Reconstruct only the evidence each panel actually saw. A stale or cross-run
    result is not usable, even if all its local candidate numbers happen to fit.
    """
    replay_bundle(snapshot, proof_sha256=proof_sha256, model=model, candidates=candidates,
                  verified=verified, trail=trail, permitted_rows=permitted_rows)
    results = {}
    for p in snapshot["panels"]:
        packet = Packet(owner, model, [permitted_rows[i] for i in p["evidence_ids"]],
                        allowed_sources=allowed_sources, synthetic=store.synthetic)
        results.update(resolve(store, packet, p))
    return results


def record_checked(store, packet, reviewed, candidate, proposition: Proposition, *, basis,
                   dimensions=None, alternative="", question="", value="", requires=(), detail_of=None,
                   readings=None, scope="standalone"):
    """Trusted review can attach an approved question and purpose or a bound detail."""
    item = resolve(store, packet, reviewed)[candidate]
    hint = item["annotation"]
    if (item["resolution"] != "matched" or item["candidates"] != [proposition.term]
            or hint["relationship"] != proposition.relationship or hint["action"] != proposition.action
            or item["target"] != candidate):
        raise ValueError("Unresolved or conflicting proposition")
    claim = item["claim"]
    return store.record(packet, proposition, claim["ids"], reason=claim["reason"],
                        confidence=claim["confidence"], discovery="independent",
                        basis=basis, policy=POLICY, dimensions=dimensions, alternative=alternative,
                        question=question, value=value, requires=requires, detail_of=detail_of,
                        readings=readings, scope=scope)
