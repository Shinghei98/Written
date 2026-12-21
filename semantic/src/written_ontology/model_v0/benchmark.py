"""Post-freeze metrics. A missing reference or unanswered question yields no truth label."""

from __future__ import annotations

import json
from collections import Counter
from html import escape
from itertools import combinations
from urllib.parse import quote

from .intake import digest, encode, read
from .store import _meta, packet, publish


def _verify_grades(rows, references, claims):
    """A historical comparison must cover the supplied references in order."""
    statuses = {
        "Matched",
        "Partial",
        "Tentative",
        "Missed",
        "Contradicted",
        "Outside scope",
    }
    if [r["ref_id"] for r in rows] != [r["id"] for r in references]:
        raise ValueError("Incorrect reference coverage or order")
    for row in rows:
        ids = row["claim_ids"]
        status = row["status"]
        if (
            status not in statuses
            or not isinstance(ids, list)
            or len(set(ids)) != len(ids)
            or set(ids) - claims.keys()
            or not row["explanation"].strip()
        ):
            raise ValueError("Invalid grade for historical comparison")
        if status not in {"Missed", "Outside scope"} and not ids:
            raise ValueError("Unsupported grade")
        if status == "Matched" and not any(
            claims[i]["confidence"] == "supported" for i in ids
        ):
            raise ValueError("No supported finding for match")


def grade_history(db, grades_path, reference_path):
    """Import a pre-existing reference comparison separately from participant responses."""

    comp = read(grades_path)
    if comp["prediction_sha256"] != _meta(db)["input_sha256"]:
        raise ValueError("Reference mapping belongs to another snapshot")
    reference = read(reference_path, comp["reference_sha256"])
    rows = comp["rows"]
    inventory = {
        k: json.loads(v) for k, v in db.execute("SELECT id,original FROM candidate")
    }
    _verify_grades(rows, reference["self_report"], inventory)
    assessment = {"source": reference, "rows": rows}
    previous = db.execute(
        "SELECT id FROM reference WHERE category='historical'"
    ).fetchone()
    if previous and previous[0] != digest(assessment):
        raise ValueError("This run already has a frozen grading baseline")
    db.execute(
        "INSERT OR IGNORE INTO reference VALUES(?, 'historical',?)",
        (digest(assessment), encode(assessment)),
    )


def _one(c):
    return (
        c["features"]["independent_events"] == 1
        and not c["features"]["unknown_event_count"]
    )


def _outcomes(rows, verdicts):
    votes = Counter(verdicts.get(c["id"], "unjudged") for c in rows)
    n = votes["true"] + votes["false"]
    return {
        "total": len(rows),
        "confirmed": votes["true"],
        "false": votes["false"],
        "unjudged": len(rows) - n,
        "confirmation_rate": round(votes["true"] / n, 4) if n else None,
    }


def _window(items, verdicts, priorities, grades):
    ids = {c["id"] for c in items}
    return {
        **_outcomes(items, verdicts),
        "single_event": sum(_one(c) for c in items),
        "multiple_families": sum(c["features"]["source_families"] >= 2 for c in items),
        "experiences": sum(c["kind"] == "experience" for c in items),
        "priority_hits": len(priorities & ids) if priorities else None,
        "reference_links": sum(bool(ids.intersection(g["claim_ids"])) for g in grades)
        if grades is not None
        else None,
    }


def evaluate(db):
    review = packet(db)
    ordered = review["claims"]
    by_id = {c["id"]: c for c in ordered}
    previous = [
        by_id[k]
        for (k,) in db.execute(
            "SELECT id FROM candidate WHERE rank IS NOT NULL ORDER BY original_position"
        )
    ]
    reviews = dict(db.execute("SELECT review,count(*) FROM decision GROUP BY review"))
    verdicts = dict(db.execute("SELECT id,truth FROM judged_examples"))
    first = {}
    for key, action in db.execute("""SELECT claim_id,action FROM feedback
            WHERE action IN ('yes','no','skip','correct') ORDER BY seq"""):
        if key in by_id:
            first.setdefault(key, {"yes": "true", "no": "false"}.get(action, action))
    priorities = {
        c for (c,) in db.execute("SELECT id FROM judged_examples WHERE priority=1")
    }
    grades = db.execute(
        "SELECT payload FROM reference WHERE category='historical' ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    ref = json.loads(grades[0])["rows"] if grades else None
    # These are co-citation diagnostics, not new semantic relationships.
    pairs = Counter()
    for c in ordered:
        families = sorted({v["family"] for v in c["contributions"] if v["event_count"]})
        pairs.update(" + ".join(pair) for pair in combinations(families, 2))

    def breakdown(items):
        return {
            str(n): _window(items[:n], verdicts, priorities, ref)
            for n in (10, 25, 100, len(items))
        }

    sources = db.execute("""SELECT e.source, count(*), count(x.evidence_id) FROM evidence e LEFT JOIN
        (SELECT DISTINCT evidence_id FROM citation JOIN candidate ON candidate.id=claim_id WHERE rank IS NOT NULL) x
        ON e.id=x.evidence_id GROUP BY e.source ORDER BY e.source""")
    info = _meta(db)
    return {
        **{
            k: review[k]
            for k in ("run_id", "packet_id", "participant_id", "model_version")
        },
        "input_sha256": info["input_sha256"],
        "weights_sha256": info.get("weights_sha256"),
        "code_sha256": info["code_sha256"],
        "snapshot": info["snapshot"],
        "model": info["model"],
        "validation": info["validation"],
        "proposal_rows": db.execute("SELECT count(*) FROM proposal").fetchone()[0],
        "coverage": {
            source: {"available": n, "cited": used} for source, n, used in sources
        },
        "all_citations": db.execute("SELECT count(*) FROM citation").fetchone()[0],
        "review_citations": sum(len(c["ids"]) for c in ordered),
        "held": dict(
            db.execute(
                "SELECT reason_held,count(*) FROM candidate WHERE rank IS NULL GROUP BY reason_held"
            )
        ),
        "concept_routes": dict(
            db.execute("SELECT route,count(*) FROM claim_topic GROUP BY route")
        ),
        "review_state": reviews,
        "event_count": db.execute("SELECT count(*) FROM feedback").fetchone()[0],
        "hidden": db.execute("SELECT count(*) FROM decision WHERE hidden=1").fetchone()[
            0
        ],
        "edited_claims": db.execute(
            "SELECT count(*) FROM decision WHERE version>0"
        ).fetchone()[0],
        "added_claims": db.execute(
            "SELECT count(*) FROM decision WHERE claim_id LIKE 'U-%'"
        ).fetchone()[0],
        "priorities": len(priorities),
        "all_priorities": db.execute(
            "SELECT count(*) FROM decision WHERE priority=1"
        ).fetchone()[0],
        "participant_references": db.execute(
            "SELECT count(*) FROM reference WHERE category='participant'"
        ).fetchone()[0],
        "historical_grades": dict(Counter(g["status"] for g in ref))
        if ref is not None
        else None,
        "original": breakdown(previous),
        "written": breakdown(ordered),
        "all": _outcomes(ordered, verdicts),
        "first_response": {
            "top10": _outcomes(ordered[:10], first),
            "overall": _outcomes(ordered, first),
            "actions": dict(Counter(first.values())),
        },
        "by_kind": {
            kind: _outcomes([c for c in ordered if c["kind"] == kind], verdicts)
            for kind in ("interest", "experience")
        },
        "by_sample": {
            kind: _outcomes(
                [by_id[q["id"]] for q in review["queue"] if q["reason"] == kind],
                verdicts,
            )
            for kind in ("top", "single", "uncertain")
        },
        "one_event": _outcomes([c for c in ordered if _one(c)], verdicts),
        "unknown_events": sum(
            bool(c["features"]["unknown_event_count"]) for c in ordered
        ),
        "independent_family_pairs": dict(pairs.most_common()),
    }


def profile(db):
    """Confirmed items first. Preserve lineage, but do not assign model evidence to a user edit."""
    rows = db.execute("""SELECT d.claim_id,d.label,d.kind,d.origin,d.truth,d.priority,c.scored
      FROM private_draft d LEFT JOIN candidate c ON c.id=d.claim_id
      ORDER BY d.priority DESC, d.truth='true' DESC, c.rank IS NULL, c.rank,d.claim_id""")
    result = []
    for key, label, kind, origin, truth, pick, payload in rows:
        item = {
            "claim_id": key,
            "label": label,
            "kind": kind,
            "origin": origin,
            "truth": truth,
            "priority": bool(pick),
        }
        if origin == "model":
            original = json.loads(payload)
            item.update(
                ids=original["ids"],
                reason=original["reason"],
                model_rank=original["rank"],
            )
        result.append(item)
    return result


def save_report(db, root):
    metrics = evaluate(db)
    publish(root / "benchmark.json", json.dumps(metrics, indent=2, ensure_ascii=False))
    publish(
        root / "private-draft.json",
        encode({"run_id": metrics["run_id"], "claims": profile(db)}),
    )
    return metrics


def overview(root, summaries):
    blocks = []
    for folder, m in summaries:
        key = escape(m["participant_id"])
        href = quote(folder.relative_to(root).as_posix())
        item = m["all"]
        grades = m["historical_grades"]
        count = sum(grades.values()) if grades else 0
        n = item["confirmed"] + item["false"]
        label = (
            f"{item['confirmed']} of {n} judged originals confirmed"
            if n
            else "Awaiting participant feedback"
        )
        title = (
            f"{count} prior reference items" if count else "No historical answer key"
        )
        review_rows = []
        for window in ("10", "25", "100"):
            for lane, caption in [("original", "Original"), ("written", "Written")]:
                v = m[lane][window]
                hits = v["reference_links"]
                review_rows.append(
                    f"<tr><td>{caption} · {v['total']}</td><td>{v['experiences']}</td>"
                    f"<td>{v['single_event']}</td><td>{v['multiple_families']}</td>"
                    f"<td>{hits if hits is not None else '—'}</td></tr>"
                )
        blocks.append(f"""<section><div class="small">{key} &nbsp; / &nbsp; {escape(m["model_version"])}</div>
          <h2>{item["total"]:,} claims</h2>
          <p>{m["by_kind"]["interest"]["total"]} interests · {m["by_kind"]["experience"]["total"]} experiences · {m["one_event"]["total"]} with one counted event</p>
          <p>{label} · {m["all_priorities"]} starred · {m["added_claims"]} added</p>
          <nav><a href="{href}/context.html">1 &nbsp; Self-description</a><a class="primary" href="{href}/review.html">2 &nbsp; Review claims →</a></nav>
          <details><summary>{title} · compare rankings</summary><div class="scroll">
          <table><thead><tr><th>First claims</th><th>Experiences</th><th>One event</th><th>Multiple families</th><th>Reference links</th></tr></thead>
          <tbody>{"".join(review_rows)}</tbody></table></div>
          <p>Reference links count prior statements with at least one linked claim in that window, including partial and tentative evidence. They do not measure accuracy.</p>
          <p>Checks cover {escape(m["validation"])}. {m["review_citations"]:,} links belong to the review list. {m["unknown_events"]} claims include evidence with unresolved event counts.</p>
          <a href="{href}/benchmark.json">All benchmark metrics</a></details></section>""")
    page = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
    <title>Written · Private pilot</title><style>
    *{box-sizing:border-box}body{margin:0;background:#f8f6ee;color:#173d34;font:16px/1.55 -apple-system,BlinkMacSystemFont,sans-serif}
    main{max-width:810px;margin:auto;padding:44px 5% 70px}h1,h2{font:normal 44px/1.06 Georgia,serif;margin:10px 0}
    h2{font-size:34px}p{margin:8px 0;color:#425c51}.small{letter-spacing:.13em;font-size:12px;text-transform:uppercase;font-weight:600}
    section{background:#fffefb;border:1px solid #d7decf;padding:clamp(16px,4vw,32px);margin-top:23px;border-radius:19px}
    nav{display:flex;gap:10px;flex-wrap:wrap;margin:22px 0}a{color:#155846}nav a{padding:11px 16px;text-decoration:none;background:#ebf1e7;border-radius:30px;font-weight:600}
    .primary{background:#174739;color:white}summary{cursor:pointer;font-weight:600}details{border-top:1px solid #d9dfd4;padding-top:15px;font-size:14px}
    .scroll{overflow:auto}table{border-collapse:collapse;width:100%;text-align:right}th,td{border-bottom:1px solid #dde5dd;padding:9px;font-variant-numeric:tabular-nums}
    th:first-child,td:first-child{text-align:left;white-space:nowrap}footer{font-size:14px;margin-top:26px}
    </style><main><div class="small">Written &nbsp; / &nbsp; Private research</div><h1>Profile review</h1>
    <p>Keep this page with the researcher. Each person gets only their own files. For an independent description, finish it before opening the predictions.</p>"""
    publish(
        root / "index.html",
        page
        + "".join(blocks)
        + """<footer>
    <b>How to finish</b><p>Use a browser to open each file. Download the answers after reviewing. The operator imports each file locally. The figures here reflect imported responses only.</p>
    <p>Both rankings use the same eligible inventory. The original order comes from the frozen report. Written uses provisional evidence weights and a source diversity adjustment. All displayed results are private.</p></footer></main></html>""",
    )
