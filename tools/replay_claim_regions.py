"""Score frozen reader output locally without model calls, training or deck writes."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from claim_region_report import write_reports
from motivation_trial import subject_granularity
from region_propositions import mapped_proposals, proposals
from written_ontology.v1 import claim_regions, pseudoalignment
from written_ontology.v1.claim_merging import VERSION as MERGE_VERSION


def _score(item, records, cutoffs, *, isolated):
    ids = [r["id"] for r in records]
    roles = item["roles"]
    partial_aggregate = isolated and item.get("aggregate") and len(item["ids"]) > 1
    granularity = subject_granularity(item)
    local_subset = isolated and len(item["ids"]) > 1
    # A newly aligned relationship depends on the other choices in this packet.
    isolated_field = isolated and item.get("method") == "pseudoalignment"
    result = claim_regions.decide_pool(
        records, readings={} if partial_aggregate else {key: roles[key] for key in ids if key in roles},
        kind=item["type"], relationship=item["relationship"], action=item["action"],
        granularity=granularity, can_infer=item["can_infer"], can_ask=item["can_ask"] and not isolated_field,
        rival="unknown" if local_subset else item["rival"],
        independence="unknown" if local_subset else item.get("independence","unknown"),
        cutoffs=cutoffs)
    if isolated_field:
        result["reason"] = "field_match_only"
    elif partial_aggregate:
        result["reason"] = "one_row_supports_only_part_of_the_aggregate"
    elif (item.get("frozen_nomination") and not local_subset and not result["roles"]
          and result["score"] is None and item["can_ask"]):
        # An already reviewed claim can nominate a question at its original evidence
        # scope. Missing per-citation judgments supply no score or automatic inference.
        result.update(decision="ask", reason="cited_reviewed_nomination_without_individual_grades")
    return result


def _confidence(result):
    grade = "support ungraded" if result["score"] is None else f'{result["confidence"]} support ({result["score"]}/4)'
    probability = result.get("calibrated_probability")
    return grade + (" · P(True) unmeasured" if probability is None else f" · P(True) ≈ {probability:.0%}")


def _display(item, pooled):
    kind = item["type"] or "unresolved"
    specificity = f'{pooled["granularity"]} · {kind}'
    if item.get("parent"):
        specificity += f' under {item["parent"]}'
    elif kind == "record":
        specificity = "literal source detail"
    if item.get("method") == "pseudoalignment":
        statement = f'Music preference · {item["term"]}'
    elif item["relationship"] == "interest":
        statement = f'Interested in {item["term"]}'
    elif item["relationship"] == "experience" and item["action"]:
        statement = f'{item["action"].replace("_"," ").capitalize()} · {item["term"]}'
    else:
        statement = item["description"]
    return dict(claim_id="/".join(item["claim_ids"]) or item["key"], term=item["term"], claim=statement,
                specificity=specificity, confidence=_confidence(pooled),
                decision=pooled["decision"], pooled_confidence=_confidence(pooled),
                pooled_decision=pooled["decision"], evidence_ids=item["ids"])


def build(data, *, cutoffs=None, assignment=False):
    observations = [{**row, "links": [], "audit": []} for row in data["observations"]]
    evidence = {r["id"]: r for r in observations}
    if len(evidence) != len(observations) or not data["verification"]["predictions_byte_identical"]:
        raise ValueError("Expected unique observations from an authenticated frozen replay")
    for draft in data["proposals"]:
        if draft["disposition"] == "keep":
            continue
        claim = draft["claim"]
        note = (f'{draft["disposition"].title()} · {draft["key"]} · {claim["label"]}. '
                f'Original Sol grade: {claim["confidence"]}. {draft["why"]}')
        if draft["final_id"]:
            note += f' Reviewed claim: {draft["final_id"]}.'
        else:
            note += ' Suppressed by the saved review. No current role grade is available.'
        for key in claim["ids"]:
            evidence[key]["audit"].append(note)
    rollup, scores = [], []

    def assess(item):
        records = [evidence[key] for key in item["ids"]]
        return dict(proposition=item, pooled=_score(item, records, cutoffs, isolated=False))

    assessed = [assess(p) for p in proposals(data)]
    if assignment:
        alignment = pseudoalignment.align(observations, assessed)
        assessed.extend(assess(p) for p in mapped_proposals(alignment))
    for assessment in assessed:
        item, pooled = assessment["proposition"], assessment["pooled"]
        rows = [evidence[key] for key in item["ids"]]
        label = _display(item, pooled)
        why = item["reason"] or "No saved claim-specific judgment."
        gate = item["eligibility_reason"]
        why += f' Profile scope: {gate}. Pooled rule: {pooled["reason"].replace("_", " ")}.'
        if item.get("dimensions_specificity"):
            why += f' Saved evidence selectivity: {item["dimensions_specificity"]}.'
        if len(item.get("merge_members", ())) > 1:
            why += (f' Combined {len(item["merge_members"])} prior wordings before scoring. '
                    f'{len(item["ids"])} distinct citation(s) remain.')
        label.update(reason=why, proposition_id=item["key"], claim_ids=item["claim_ids"],
                     prior=item["prior"])
        rollup.append(label)
        per_observation = {}
        for r in rows:
            key = r["id"]
            local = _score(item, [r], cutoffs, isolated=True)
            role = local["roles"].get(key) or item["roles"].get(key, "unrated")
            note = f'Role for this claim: {role}. Single-row rule: {local["reason"].replace("_"," ")}. {why}'
            if len(rows) > 1 and item["relationship"] == "experience" and key in item["roles"]:
                note += " This row contributes its own instance. The pooled account can describe several."
            r["links"].append(dict(label, decision=local["decision"], confidence=_confidence(local), reason=note))
            per_observation[key] = local
        scores.append(dict(proposition=item, pooled=pooled, per_observation=per_observation))
    counts = Counter(r["decision"] for r in rollup)
    linked = sum(bool(r["links"]) for r in observations)
    report = dict(title=f'Written · {len(observations)} frozen observations and their claims',
                  summary=[f'{len(observations)} observations from {len({r["source"] for r in observations})} sources. '
                           f'{len(data["proposals"])} original proposals, {len(data["claims"])} retained claim IDs, '
                           f'{len(rollup)} distinct propositions after separating relationships and merging equivalent targets.',
                           f'{counts["infer"]} infer, {counts["ask"]} ask, {counts["suppress"]} suppress. '
                           f'{linked} observations are cited by retained propositions.'],
                  limitations=[
                      "Each row shows the saved reader’s citations and their contribution. An empty row means the frozen reader linked no retained claim. It leaves other plausible interpretations open.",
                      "Single-row results isolate a citation from its saved review. The reader originally saw other evidence. A single row cannot verify a multi-row aggregate.",
                      "Term specificity describes how narrow the subject is. Weak (1), moderate (2), strong (3) and reinforced (4) are ordinal evidence grades. Zero means no positive evidence. Each P(True) is shown separately and requires feedback from a comparable pattern.",
                      "The initial policy makes zero automatic inferences. A frozen, reviewed claim with citations can nominate a question even if no individual citation was graded. That nomination applies only to the original evidence group.",
                      "Ask means eligible for confirmation. Playback, orders and bookings remain observations even when a profile claim is suppressed. Card selection and publication are separate.",
                  ], observations=observations, claims=rollup)
    result = dict(version=claim_regions.VERSION, merge_version=MERGE_VERSION,
                  cutoffs=(cutoffs or claim_regions.Cutoffs()).to_dict(),
                  verification=data["verification"], assessments=scores, report=report)
    if assignment:
        result["alignment"] = alignment
        report["limitations"].append(
            "A percentage allocates evidence among compatible explanations of the same kind. "
            "It measures relative support within that choice. The chance of a True answer is still unmeasured.")
        names = alignment["targets"]
        for group in alignment["classes"]:
            for eid in group["ids"]:
                shares = []
                for k, p in group["assigned"].items():
                    name = names[k]
                    fields = name.get("fields", {}).get(eid, [])
                    origin = " + ".join(fields) or "review"
                    shares.append(f'{name["term"]} ({origin}) {group["local"][k]:.1%} → {p:.1%}')
                evidence[eid].setdefault("assignment", []).append(
                    f'{group["scope"].capitalize()} · ' + " · ".join(shares))
    return result


def save(result, folder):
    write_reports(result["report"], folder)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as tmp:
        path = Path(tmp.name)
        try:
            json.dump(result, tmp, ensure_ascii=False, indent=2, allow_nan=False)
            tmp.flush()
            os.replace(tmp.name, folder / "result.json")
        finally:
            path.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--cutoffs", type=Path, help="Optional previously fitted policy")
    args = parser.parse_args()
    policy = claim_regions.Cutoffs.from_dict(json.loads(args.cutoffs.read_text())) if args.cutoffs else None
    result = build(json.loads(args.input.read_text()), cutoffs=policy)
    save(result, args.folder)
    print("\n".join(result["report"]["summary"]))
