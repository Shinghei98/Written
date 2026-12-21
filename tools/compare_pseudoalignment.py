"""Compare one frozen, merged replay against whole-inventory assignment offline."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from compare_claim_merges import evidence, index
from replay_claim_regions import build, save
from written_ontology.v1 import claim_regions, pseudoalignment


def compare(data, baseline, predictions):
    verification = data["verification"]
    if (verification["model_calls"] != 0 or not verification["saved_response_files_byte_identical"]
            or sha256(predictions).hexdigest() != verification["prediction_sha256"]):
        raise ValueError("Expected the original frozen predictions")
    sealed = json.loads(predictions)
    claims = index(data["claims"], lambda r: r["id"])
    originals = index(sealed["claims"], lambda r: r["id"])
    if claims.keys() != originals.keys() or any(
            any(claims[key].get(k) != v for k, v in claim.items()) for key, claim in originals.items()):
        raise ValueError("Frozen claims differ")
    source = index(sealed["evidence"], lambda r: r["id"])
    approved = evidence(baseline)
    if (approved.keys() != source.keys() or any(
            any(source[k].get(field) != value for field, value in row.items())
            or any(source[k].get(flag) for flag in ("excluded", "hidden", "revoked"))
            for k, row in approved.items())):
        raise ValueError("Frozen observations differ")
    cutoffs = claim_regions.Cutoffs.from_dict(baseline["cutoffs"])
    if build(data, cutoffs=cutoffs) != baseline:
        raise ValueError("Could not reproduce the merged baseline exactly")
    result = build(data, cutoffs=cutoffs, assignment=True)
    if evidence(result) != approved:
        raise ValueError("Evidence changed during assignment")
    old = index(baseline["assessments"], lambda r: r["proposition"]["key"])
    new = index(result["assessments"], lambda r: r["proposition"]["key"])
    shared = old.keys() & new.keys()
    changes = {k: [old[k]["pooled"]["decision"], new[k]["pooled"]["decision"]]
               for k in sorted(shared) if old[k]["pooled"]["decision"] != new[k]["pooled"]["decision"]}
    for key in shared:
        if old[key]["proposition"]["ids"] != new[key]["proposition"]["ids"]:
            raise ValueError("Original citation set changed")
    gained, lost = sorted(new.keys() - old.keys()), sorted(old.keys() - new.keys())

    # Compare against the original links and an unweighted recurrence rule.
    direct = pseudoalignment.align(data["observations"], baseline["assessments"], include_fields=False)
    alignment = result["alignment"]

    def ambiguous(mapping):
        return sorted({eid for g in mapping["classes"] if len(g["roles"]) > 1 for eid in g["ids"]})

    # Use exactly the same field candidates and deduplicated choices in both arms.
    seen = {}
    for group in alignment["classes"]:
        if group["choice"]:
            for key in group["roles"]:
                seen.setdefault(key, set()).add(group["choice"])
    repeated = sorted(k for k, t in alignment["targets"].items() if t["origin"] == "metadata"
                      and t["kind"] != "credit" and len(seen.get(k, ())) > 1)
    result["comparison"] = dict(gained=gained, lost=lost, changes=changes,
                                ambiguous_review_only=ambiguous(direct),
                                ambiguous_with_fields=ambiguous(alignment),
                                repeated_fields=repeated)
    report = result["report"]
    report["title"] = "Written · Assignment compared with the frozen review"
    report["claims"].sort(key=lambda row: row["proposition_id"] not in gained)

    def labels(keys, items):
        return ", ".join(items[k]["proposition"]["term"] for k in keys) or "none"

    report["summary"][:0] = [
        f'{len(old)} → {len(new)} propositions. Added {labels(gained, new)}. '
        f'Lost {labels(lost, old)}. {len(changes)} existing decisions changed.',
        f'{len(ambiguous(direct))} observations had competing positive readings of the same kind. '
        f'Including structured fields gave {len(ambiguous(alignment))} such observations. '
        f'The simple repeated-field comparison found '
        f'{", ".join(alignment["targets"][k]["term"] for k in repeated) or "none"}.',
    ]
    report["limitations"].insert(0,
        "This experiment adds candidate questions to the frozen review. It preserves every original "
        "decision by design. Matching counts cannot establish accuracy or recall at a fixed question budget.")
    report["limitations"].append(
        "Review links span all sources. Additional matches use music credits and primary genres. "
        "Tracks with the same album and addition or playback day share one vote. "
        "Raw credits can represent several people and stay provisional. "
        "A single available explanation receives the full conditional share.")
    numbers = {row["id"]: i for i, row in enumerate(data["observations"], 1)}
    for key in gained:
        item = new[key]
        claim = item["proposition"]
        ids = sorted(numbers[eid] for eid in claim["ids"])
        report["summary"].append(
            f'{claim["term"]} · {item["pooled"]["decision"]} · '
            f'{alignment["targets"][key]["choices"]} grouped choices from observations '
            f'{", ".join(map(str, ids))}.')
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.folder.resolve() == args.baseline.resolve().parent:
        parser.error("Choose a separate comparison folder")
    result = compare(json.loads(args.input.read_bytes()), json.loads(args.baseline.read_bytes()),
                     args.predictions.read_bytes())
    save(result, args.folder)
    print("\n".join(result["report"]["summary"]))
