"""Small private read model for Memories. Build only from checked worker records."""
from collections import defaultdict
import json
import unicodedata

import ontology_deck
import memory_lists
import swipe_receipts as receipts
from written_ontology import public_names, sol_recall, observation_rows, term_policy
from written_ontology.v1 import diagnosticity, memory_terms
from written_ontology.v1.claims import alias_key


def _line(text):
    if not isinstance(text, str):
        raise ValueError("Invalid review field")
    return " ".join(text.split())


def _display(row, expected=None):
    ref = receipts.record(row)
    if expected is not None and ref != expected:
        raise ValueError("Changed review evidence")
    if row.get("action") == "Unverified AI interpretation" and (
            "observation" in row or "extraction" in row):
        # Older receipts bind specific passages. New report rows use the
        # complete prepared context and the ordinary source preview below.
        note = row.get("observation")
        if not isinstance(note, str) or note.strip().casefold() == "unresolved":
            raise ValueError("Missing report observation")
        context = _line(sol_recall.quoted_observation(row, note).replace("\n", " … "))
    elif row.get("photo") and row.get("scan"):
        context = _line(observation_rows.grounding_text(row))
    else:
        context = _line(row.get("context") or "")
    return dict(id=ref["id"], source=ref["source"], action=_line(row.get("action") or "") or "recorded",
                date=_line(row.get("date") or ""),
                context=context if len(context) <= 320 else context[:319].rstrip()+"…")


def claim_id(claim):
    kind = {"pattern":"other", "interest":"interest", "experience":"experience"}[claim["kind"]]
    normalized = _line(unicodedata.normalize("NFKC", _line(claim["label"]))).casefold()
    return "K"+receipts.digest([kind, normalized])[:32]


def projected_id(claim, decision, correction_ids=None, *, inventory=None):
    correction = (correction_ids or {}).get(claim["id"])
    if correction and not (inventory and decision.get("memory_term") and inventory.ambiguous_subject(claim)):
        return correction
    return memory_terms.proposition_id(claim, decision, inventory=inventory) or claim_id(claim)


def _correction_ids(claims, review):
    """Keep edits bound to the exact reviewed proposition, independently of display."""
    audit = review.get("ontology") or {}
    if audit.get("selection_version") != ontology_deck.cards.POLICY:
        return {}
    by_id = {c["id"]: c for c in claims}
    rows, matches = defaultdict(list), defaultdict(list)

    def bind(row, direct, subject=None):
        assessment = row.get("diagnosticity") or {}
        if assessment.get("method") != "contextual" or assessment.get("verdict") != "ask":
            return
        # A shared citation can support different subjects and actions. Only
        # a positive, direct reading of the exact proposition carries an edit.
        roles = assessment.get("roles", {})
        for ref in row.get("claim_ids", ()):
            c = by_id.get(ref)
            if not c or review["outcomes"].get(ref) != row["outcome"]:
                continue
            tag = ontology_deck._hint(c)
            if (tag and all(tag[k] == row.get(k) for k in ("type", "relationship", "action"))
                    and (alias_key(tag["term"]) == alias_key(subject) if subject is not None else
                         ontology_deck._term(tag["type"], tag["term"]) == row.get("term_id"))
                    and any(i in direct and diagnosticity.FACTOR.get(roles.get(i)) for i in c["ids"])):
                matches[ref].append(row["proposition"])

    for row in audit.get("rows", ()):
        if row.get("selected") is True and row.get("question_id"):
            rows[row["question_id"]].append(row)
        elif (row.get("form") == "genre" and row.get("selected") is False
              and row.get("decision") == "review_only" and row.get("outcome") == "internal"
              and all(receipts._hash(row.get(k)) for k in ("proposition", "receipt_sha256", "score_sha256"))):
            # A music classification keeps its edit key even without a swipe.
            bind(row, set(row.get("direct_ids", ())))
    for q in review["questions"]:
        trace = q.get("ontology_trace") or {}
        candidates = rows.get(q.get("id"), ())
        subject = q.get("subject")
        if (len(candidates) != 1 or trace.get("selection_version") != audit["selection_version"]
                or trace.get("selected") is not True or trace.get("decision") not in ("ready", "conditional")
                or not all(receipts._hash(trace.get(k)) for k in ("proposition", "receipt_sha256", "score_sha256"))
                or not isinstance(subject, str) or not subject.strip() or subject != subject.strip()):
            continue
        row, = candidates
        if (any(row.get(k) != v for k, v in trace.items()) or row.get("outcome") != "ask"
                or row.get("claim_ids") != q.get("claim_ids")):
            continue
        direct = set(row.get("direct_ids", ())).intersection(q.get("evidence_ids", ()))
        bind(row, direct, subject)
    return {ref: "K"+keys[0][:32] for ref, keys in matches.items() if len(keys) == 1}


def project(report, digest, excluded, *, names=None, correction_ids=None, origin_rows=None):
    """Preserve rank and all cited records, independent of the much smaller swipe deck."""
    excluded = set(excluded)
    index = {r["id"]:r for r in report["evidence"]}
    if len(index) != len(report["evidence"]) or not excluded <= index.keys():
        raise ValueError("Ambiguous review inventory")
    for key in excluded:
        del index[key]
    groups, origins, seen, displays = {}, {}, set(), {}
    rankings = defaultdict(list)
    terms = defaultdict(dict)
    eligibility = report.get("eligibility", {})
    # Archived reviews can predate a decision. Apply current eligibility before
    # alias resolution without mutating the report, its receipts or cited rows.
    permitted = []
    suppressed = set()
    for claim in report["claims"]:
        if excluded.intersection(claim["ids"]):
            continue
        if not index.keys() >= set(claim["ids"]):
            raise ValueError("Missing review evidence")
        sources = {index[i]["source"] for i in claim["ids"]}
        if term_policy.excluded_finding(claim.get("ontology"), memory_terms.decision_for(claim, eligibility), sources):
            suppressed.add(claim["id"])
        else:
            permitted.append(claim)
    inventory = memory_terms.TermInventory(permitted, eligibility, names=names)
    for c in report["claims"]:
        ids = c["ids"]
        if c["id"] in seen or not ids or len(ids) != len(set(ids)):
            raise ValueError("Ambiguous claim")
        seen.add(c["id"])
        # The rationale can expose any one of its inputs, even after redacting a single row.
        if c["id"] in suppressed or excluded.intersection(ids):
            continue
        kind = {"pattern":"other", "interest":"interest", "experience":"experience"}[c["kind"]]
        label = _line(c["label"])
        # Keep correction IDs and raw evidence independent of translated display.
        # Only substitute the entire reviewed entity, never a phrase inside a fact.
        name = (names or {}).get(c["id"]) or public_names.pair((c.get("ontology") or {}).get("term",""))
        if name and public_names.key(label) in {public_names.key(s) for s in name.variants()}:
            label = name.display
        else:
            label = public_names.display(label)
        if not label or c["confidence"] not in ("supported","tentative"):
            raise ValueError("Invalid review claim")
        decision = memory_terms.decision_for(c, eligibility)
        key = projected_id(c, decision, correction_ids, inventory=inventory)
        term = inventory.coordinates(c)
        if term:
            terms[key][term["term_id"], term["term_action"]] = term
        else:
            terms[key][None] = None
        group = groups.setdefault(key, dict(id=key, kind=kind, label=label,
            reason=_line(c["reason"]), confidence=c["confidence"], model=report["model"], evidence={}))
        # Evidence strength and user confirmation are independent. Where the
        # same proposition has several readings, keep the strongest explanation.
        if group["confidence"] == "tentative" and c["confidence"] == "supported":
            group.update(confidence="supported", reason=_line(c["reason"]))
        origins.setdefault(key, []).append(c["id"])
        if origin_rows is not None:
            origin_rows.setdefault(key, []).append(dict(c, _subject_id=inventory.subject_id(c)))
        rankings[key].append((c["confidence"], memory_lists.metadata(report, c, index)))
        for i in ids:
            if i not in displays:
                displays[i] = _display(index[i])
            row = displays[i]
            group["evidence"][row["id"]] = row
    for key, group in groups.items():
        group["evidence"] = list(group["evidence"].values())
        group["receipt"] = receipts.digest(["written-claim-v1", digest, origins[key], group])
        # List coordinates describe the existing claim. Editing and evidence
        # drill-down still use the same receipt, including for archived reports.
        ranked = [entry for tier, entry in rankings[key] if tier == group["confidence"]]
        # Old flat reports may have collapsed multiple actions into one receipt.
        # A mixed receipt cannot be assigned a more specific identity retroactively.
        coordinates = list(terms[key].values())
        if len(coordinates) == 1 and coordinates[0]:
            group.update(coordinates[0])
        group["memory_lists"] = sorted({label for entry in ranked for label in entry["memory_lists"]})
        group["evidence_score"] = max((entry["evidence_score"] for entry in ranked
                                       if entry["evidence_score"] is not None), default=None)
    return list(groups.values()), index


def question_evidence(cards, delivery, index):
    """Look up citations from the completed import by their exact immutable receipt."""
    result = []
    for card, wire in zip(cards, delivery, strict=True):
        proof = wire["provenance"]
        rows = []
        for ref in proof["records"]:
            if proof["stage"] != "sealed":
                raise ValueError("Unsealed evidence")
            row = index[ref["local_id"]]
            rows.append(_display(row, ref))
        if [r["id"] for r in rows] != proof["evidence_ids"]:
            raise ValueError("Mismatched review evidence")
        result.append(dict(receipt=proof["receipt"], evidence=rows))
    return result


def inventory(report, digest, excluded, *, review=None, origin_rows=None):
    names = {}
    correction_ids = {}
    if review is not None and "outcomes" in review:
        # Sealed source evidence remains intact, including witnesses cited by
        # another proposition. Only project reviewed claims to Memories.
        routes = review["outcomes"]
        withheld = set(excluded)
        permitted = {c["id"] for c in report["claims"] if not withheld.intersection(c["ids"])}
        if (review["prediction_sha256"] != digest or set(review["excluded_evidence_ids"]) != withheld
                or set(routes) != permitted or set(routes.values()) - {"infer","ask","internal","exclude"}):
            raise ValueError("Mismatched private claim review")
        linked = {k for q in review["questions"] for field in ("auto_verify_ids", "inherit_ids")
                  for k in q.get(field, ())}
        if not linked <= permitted:
            raise ValueError("Unbound private detail")
        for q in review["questions"]:
            if q.get("public_name") and set(q["claim_ids"]) <= permitted:
                name = public_names.pair(q["public_name"])
                for key in q["claim_ids"]:
                    names[key] = name
        # Swipe routing says which questions to ask. The independently
        # reviewed claims keep their own kind and their evidence strength.
        claims = [c for c in report["claims"] if routes.get(c["id"]) in ("ask", "internal", "infer")]
        report = dict(report, claims=claims)
        correction_ids = _correction_ids(claims, review)
    claims, index = project(report, digest, excluded, names=names, correction_ids=correction_ids, origin_rows=origin_rows)
    withheld = [receipts.record(row)["id"] for row in report["evidence"] if row["id"] in excluded]
    return claims, index, withheld
