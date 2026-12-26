"""Private replay of a frozen interest profile through Written's Swift percentage code.

Run from the repo root with a case.sqlite3, its matching profile.json and a
private JSON review. Each review has input_sha256, excluded (claim IDs) and
topics ([{kind, label, claims:[...]}]). Labels must be reviewed independently
of rank. No raw evidence text is needed by the scorer. No remote reads or writes.
"""
import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import subprocess


def read_snapshot(case, profile, review):
    with sqlite3.connect(case.resolve().as_uri() + "?mode=ro&immutable=1", uri=True) as db:
        meta = {k: json.loads(v) for k, v in db.execute(
            "select name,payload from meta where name in ('participant_id','input_sha256','snapshot')")}
    raw = profile.read_bytes()
    if not (meta["input_sha256"] == sha256(raw).hexdigest() == review["input_sha256"]):
        raise ValueError("Review and frozen profile must match this case")
    return meta, json.loads(raw)


def signals(profile, review):
    evidence = {e['id']: e for e in profile['evidence']}
    supported = {c['id']: c for c in profile['claims']
                 if c['kind'] == 'interest' and c['confidence'] == 'supported'}
    if len(evidence) != len(profile['evidence']) or len({c['id'] for c in profile['claims']}) != len(profile['claims']):
        raise ValueError("Repeated record identifier")
    excluded = set(review['excluded'])
    if not excluded.issubset(supported):
        raise ValueError("Unrecognized exclusion")
    topics = defaultdict(set)
    for topic in review["topics"]:
        label = topic['label'].strip()
        kind = topic['kind']
        if kind not in {'concept', 'musicGenre', 'workGenre'} or not label or not topic['claims']:
            raise ValueError("Expected a reviewed concept or genre")
        for ref in topic['claims']:
            if ref not in supported or ref in excluded:
                raise ValueError("Cannot name a withheld or unsupported interest")
            topics[ref].add((kind, label))

    # A repeated action, playlist duplicate or citation shared across claims
    # gets one vote. Never collapse all missing event IDs into a single vote.
    events = defaultdict(set)
    sources = {}
    for ref, claim in supported.items():
        if ref in excluded:
            continue
        for key in claim['ids']:
            row = evidence[key]
            if row.get('historical_only') or not row.get('event'):
                continue
            event = row['event']
            events[event].update(topics[ref])
            if sources.setdefault(event, row['source']) != row['source']:
                raise ValueError("Resolve cross-source event identity before scoring")
    counts = Counter(sources.values())
    for i, event in enumerate(sorted(events)):
        yield dict(id=str(i), weight=1 / math.sqrt(counts[sources[event]]),
                   keywords=[dict(kind=k, label=t) for k, t in sorted(events[event])])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('case', 'profile', 'review'):
        parser.add_argument(name, type=Path)
    parser.add_argument('--raw', action='store_true', help="One vote per event without source balancing")
    parser.add_argument('--withhold', action='append', default=[], metavar='KIND=LABEL',
                        help='Exclude an exact typed label from display only. Repeat for aliases.')
    args = parser.parse_args()
    for rule in args.withhold:
        kind, _, label = rule.partition('=')
        if kind not in {'concept', 'musicGenre', 'workGenre'} or not label.strip():
            parser.error('use --withhold musicGenre=Pop or another typed label')
    review = json.loads(args.review.read_bytes())
    meta, profile = read_snapshot(args.case, args.profile, review)
    items = list(signals(profile, review))
    if args.raw:
        for item in items:
            item['weight'] = 1
    proc = subprocess.run([str(Path(__file__).with_name('test_match_profile.sh').resolve()), '--rank', *args.withhold],
                          input=json.dumps(items), text=True, capture_output=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr)
    print(json.dumps(dict(case=meta['participant_id'], snapshot=meta['snapshot'], events=len(items),
                          withheld=args.withhold, named_events=sum(bool(i['keywords']) for i in items),
                          mode="raw" if args.raw else "square-root source weighting",
                          highlights=json.loads(proc.stdout)), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
