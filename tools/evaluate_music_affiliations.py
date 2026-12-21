"""Score saved catalogue decisions offline with python tools/evaluate_music_affiliations.py predictions.json.

Give the global investigator only fixtures/music_affiliations_inputs.json. Keep the gold file
and synthetic decoys out of any shared catalogue. Predictions are keyed by case
ID with a status and a works list. Each work is a name or an object with name
and optional medium and relation. Score the composition's work identity even
for a cover. The original recording's role does not assert use of the cover.
"""
import argparse
import json
from pathlib import Path
import unicodedata


INPUTS = Path(__file__).with_name("fixtures") / "music_affiliations_inputs.json"
GOLD = INPUTS.with_name("music_affiliations_gold.json")


def benchmark_job():
    """Use the production packet format in isolation. No answer file or worker cache."""
    import direct_claims
    rows = []
    for case, data in json.loads(INPUTS.read_text(encoding="utf-8")).items():
        context = f"{data['title']} · {data['artist']}"
        if data.get("composer"):
            context += " · composer=" + data["composer"]
        rows.append(dict(id=case, source="apple_music", context=context, action="Library track",
                         date=None, event=case))
    return direct_claims.investigation(rows)


def from_reply(raw):
    """Count only explicit work hypotheses. Silence is not a verified absence."""
    import run_sol_analysis
    job = benchmark_job()
    results = run_sol_analysis._validate(job, raw)
    predictions = {}
    for item in results["items"]:
        if item["form"] != "interest_work":
            continue
        for key, role in item["roles"].items():
            if role in {"context", "against"}:
                continue
            works = predictions.setdefault(key, dict(status="identified", works=[]))["works"]
            works.append(dict(name=item["name"]))
    return predictions


def _key(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Each work requires a name")
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def score(predictions):
    """Measure links per input. Missing and uncertain answers still cost recall."""
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    if not isinstance(predictions, dict) or predictions.keys() - gold.keys():
        raise ValueError("Unknown case IDs or invalid predictions")
    aliases = {_key(alias): row["work"] for row in gold.values() if row["work"]
               for alias in [row["work"], *row.get("aliases", [])]}
    found, mismatches, uncertain = {}, [], []
    for case, answer in predictions.items():
        if not isinstance(answer, dict):
            raise ValueError(f"Invalid prediction for {case}")
        status, works = answer.get("status"), answer.get("works", [])
        if (status not in ("none_known", "identified", "uncertain")
                or not isinstance(works, list) or bool(works) != (status == "identified")):
            raise ValueError(f"Inconsistent status or works for {case}")
        if status == "uncertain":
            uncertain.append(case)
        found[case] = set()
        for entry in works:
            link = entry if isinstance(entry, dict) else {"name": entry}
            name = _key(link.get("name"))
            work = aliases.get(name, name)
            found[case].add(work)
            # Report metadata mistakes separately from work recognition.
            if work == gold[case]["work"]:
                for field in ("medium", "relation"):
                    if field in link and field in gold[case] and link[field] != gold[case][field]:
                        mismatches.append([case, field, link[field], gold[case][field]])

    expected = {(k, v["work"]) for k, v in gold.items() if v["work"]}
    predicted = {(k, w) for k, values in found.items() for w in values}
    hits = len(expected & predicted)
    pairs = [(k, v["equivalent_to"]) for k, v in gold.items() if "equivalent_to" in v]
    # Two silences do not demonstrate consistency.
    failed_pairs = [(a, b) for a, b in pairs if not found.get(a) or found[a] != found.get(b)]
    return dict(
        precision=hits / len(predicted) if predicted else None,
        recall=hits / len(expected),
        consistency=(len(pairs) - len(failed_pairs)) / len(pairs),
        coverage=len(found) / len(gold),  # Explicit uncertainty counts as a response.
        decided_coverage=(len(found) - len(uncertain)) / len(gold),
        cases=len(gold), expected_links=len(expected), predicted_links=len(predicted), hits=hits,
        missing_cases=sorted(gold.keys() - found.keys()), uncertain=sorted(uncertain),
        missed=sorted(expected - predicted), unexpected=sorted(predicted - expected),
        inconsistent_or_unresolved=failed_pairs, metadata_mismatches=sorted(mismatches))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("predictions", type=Path, nargs="?")
    action.add_argument("--request", action="store_true", help="Print the blind prompt and schema only")
    action.add_argument("--reply", type=Path, help="Score a saved raw music reply")
    args = parser.parse_args()
    if args.request:
        job = benchmark_job()
        result = dict(prompt=job.prompt(), schema=job.schema)
    else:
        data = json.loads((args.predictions or args.reply).read_text(encoding="utf-8"))
        result = score(from_reply(data) if args.reply else data)
    print(json.dumps(result, indent=2, ensure_ascii=False))
