"""Small private read model for Memories. Build only from checked worker records."""
from collections import defaultdict
import json
import unicodedata

import ontology_deck
import swipe_receipts as receipts
from written_ontology import public_names, sol_recall, observation_rows
from written_ontology.v1 import diagnosticity
from written_ontology.v1.claims import alias_key


def _line(text):
    if not isinstance(text, str):
        raise ValueError("Invalid review field")
    return " ".join(text.split())


def _display(row, expected=None):
    ref = receipts.record(row)
    if expected is not None and ref != expected:
        raise ValueError("Changed review evidence")
    if sol_recall.needs_observation(row):
        # The record digest covers the complete report. Show only the quoted
        # passages seen by the investigator, marking gaps between excerpts.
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


def project(report, digest, excluded, *, details=(), names=None, correction_ids=None):
    """Preserve rank and all cited records, independent of the much smaller swipe deck."""
    excluded = set(excluded)
    index = {r["id"]:r for r in report["evidence"]}
    if len(index) != len(report["evidence"]) or not excluded <= index.keys():
        raise ValueError("Ambiguous review inventory")
    for key in excluded:
        del index[key]
    groups, origins, seen, displays = {}, {}, set(), {}
    for c in report["claims"]:
        ids = c["ids"]
        if c["id"] in seen or not ids or len(ids) != len(set(ids)):
            raise ValueError("Ambiguous claim")
        seen.add(c["id"])
        # The rationale can expose any one of its inputs, even after redacting a single row.
        if excluded.intersection(ids):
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
        key = (correction_ids or {}).get(c["id"]) or claim_id(c)
        group = groups.setdefault(key, dict(id=key, kind=kind, label=label,
            # Confidence describes the evidence. Only owner feedback can confirm a profile entry.
            reason=_line(c["reason"]), confidence="tentative", model=report["model"], evidence={}))
        # The stable correction key always uses the original proposition.
        if c["id"] not in details:
            group["kind"] = kind
        elif key not in origins:
            group["kind"] = "other"
        origins.setdefault(key, []).append(c["id"])
        for i in ids:
            if i not in index:
                raise ValueError("Missing review evidence")
            if i not in displays:
                displays[i] = _display(index[i])
            row = displays[i]
            group["evidence"][row["id"]] = row
    for key, group in groups.items():
        group["evidence"] = list(group["evidence"].values())
        group["receipt"] = receipts.digest(["written-claim-v1", digest, origins[key], group])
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


def inventory(report, digest, excluded, *, review=None):
    details = set()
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
        claims = []
        for c in report["claims"]:
            route = routes.get(c["id"])
            if route in ("ask", "internal", "infer"):
                # Retain old automatic assertions for inspection as unconfirmed evidence.
                if route != "ask":
                    details.add(c["id"])
                claims.append(c)
        report = dict(report, claims=claims)
        correction_ids = _correction_ids(claims, review)
    claims, index = project(report, digest, excluded, details=details, names=names, correction_ids=correction_ids)
    withheld = [receipts.record(row)["id"] for row in report["evidence"] if row["id"] in excluded]
    return claims, index, withheld
