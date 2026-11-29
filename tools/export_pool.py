#!/usr/bin/env python3
"""Export every internal tester's distilled records into one analysis file.

    set -a; source ~/.written/env; set +a
    python3 tools/export_pool.py tools/out/pool.csv

**The pool already exists**: every source's rows reach `public.distilled_records`
through `SyncService.push`, keyed to the account (owner, 2026-11-28: "all the
distilled information … to a common congregation for analysis" — testing stage,
internal users only). This reads it across accounts in one pass:

- **latest version of each item**, through `summary_distilled_records` (the
  table is append-only; the view is the union, not the sum);
- **struck-off rows left out** — a `BanList` removal is never used or counted;
- **accounts pseudonymised** as P1, P2, … in order of first distillation; the
  mapping to account ids is written beside the file only with `--key`;
- **Google user data excluded by default** — `youtube` and `google_calendar`.
  YouTube's III.E.3.b forbids access by anyone but the authorizing user, and
  the privacy policy Google verified names our host as the only party
  receiving Google data.
- **`--include-youtube` adds YouTube, by the owner's direction (2026-11-28:
  "the youtube data must be channeled to the same congregate. its for internal
  testing and under full consent")**, told that III.E.3.b is Google's term and
  consent does not move it. Opt-in per run, so every such file is a decision.
  **The 30-day retention still binds the copy**: the database sweep cannot
  reach a file, so every run deletes `pool*youtube*.csv` older than 30 days
  in the output's folder, and a YouTube export is named so it can be found.
  Google Calendar stays out;
- `health/biological_sex` is never in the pool at all (`localOnlyTypes`).

UTF-8 with a BOM and RFC 4180 quoting, per the project's encoding rule. The
output is personal data: write it under `tools/out/` (git-ignored), never commit
it.
"""
import argparse
import csv
import os
import pathlib
import sys
import time

EXCLUDED_SOURCES = ("youtube", "google_calendar")
COLUMNS = ["participant", "source", "data_type", "item_id", "name", "creator", "detail", "extra",
           "collected_at", "distilled_at"]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", help="CSV to write (under tools/out/)")
    parser.add_argument("--key", help="also write participant -> account id here")
    parser.add_argument("--include-youtube", action="store_true",
                        help="add YouTube rows (owner's direction; file named *youtube*, expires in 30 days)")
    args = parser.parse_args()

    out = pathlib.Path(args.out)
    excluded = [s for s in EXCLUDED_SOURCES if not (args.include_youtube and s == "youtube")]
    if args.include_youtube and "youtube" not in out.name:
        out = out.with_name(f"{out.stem}-youtube-{time.strftime('%Y%m%d')}{out.suffix}")
    # YouTube's 30-day retention reaches the copies too.
    for old in out.parent.glob("pool*youtube*.csv"):
        if time.time() - old.stat().st_mtime > 30 * 24 * 3600:
            old.unlink()
            print(f"deleted expired YouTube export: {old.name}")

    url = os.environ.get("WRITTEN_DATABASE_URL")
    if not url:
        print("WRITTEN_DATABASE_URL is not set (source ~/.written/env)", file=sys.stderr)
        return 2
    import psycopg

    with psycopg.connect(url, prepare_threshold=None) as connection, connection.cursor() as cursor:
        cursor.execute("""
            select user_id, min(distilled_at) from public.distilled_records
            group by user_id order by 2, 1
        """)
        participants = {row[0]: f"P{i + 1}" for i, row in enumerate(cursor.fetchall())}
        cursor.execute("""
            select user_id, source, data_type, item_id, name, creator, detail, extra,
                   collected_at, distilled_at
            from public.summary_distilled_records
            where removed_at is null and source <> all(%s)
            order by user_id, source, data_type, item_id
        """, (excluded,))
        rows = cursor.fetchall()

    counts: dict[str, int] = {}
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(COLUMNS)
        for user_id, *rest in rows:
            writer.writerow([participants.get(user_id, "P?"), *["" if v is None else v for v in rest]])
            counts[rest[0]] = counts.get(rest[0], 0) + 1

    if args.key:
        with open(args.key, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["participant", "account_id"])
            for user_id, label in participants.items():
                writer.writerow([label, user_id])

    print(f"{len(rows)} rows from {len(participants)} participants -> {out}")
    for source, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"  {source:20} {n}")
    print(f"excluded: {', '.join(excluded)} (Google user data)")
    if args.include_youtube:
        print("contains YouTube data: deleted automatically after 30 days; never commit or share outside the team")
    return 0


if __name__ == "__main__":
    sys.exit(main())
