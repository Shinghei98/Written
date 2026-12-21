"""Private, read-only operator pages. Participant downloads never contain these pages."""

from __future__ import annotations

import calendar
import json
from datetime import date
from html import escape as h

from ..model_v0.intake import encode, read
from ..model_v0.store import publish
from . import PROTOCOL, WAVES
from .records import latest, session
from .results import _current
from .study import SLOTS, location, person, role

CSS = """
*{box-sizing:border-box}body{margin:0;background:#f6f4ec;color:#203d32;font:16px/1.55 -apple-system,BlinkMacSystemFont,sans-serif}
main{width:min(1060px,92%);margin:0 auto;padding:44px 0 90px}
h1,h2,h3{font:normal clamp(34px,5vw,51px)/1.12 Georgia,serif;letter-spacing:-.025em;margin:12px 0}
h2{font-size:30px}h3{font-size:22px}h4{margin:16px 0 3px}
p{margin:6px 0;max-width:76ch}small,footer,.note{font-size:14px;color:#576359}
.tag{font-size:12px;text-transform:uppercase;font-weight:650;letter-spacing:.15em}
section,details.block{border-radius:17px;background:#fffefa;border:1px solid #d6ddd1;padding:clamp(15px,3vw,26px);margin:18px 0}
header{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
nav{display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin:18px 0 4px}
a{color:#185845;text-underline-offset:3px}nav a{background:#edf2e8;text-decoration:none;padding:10px 15px;border-radius:24px;font-weight:580}
a.primary{background:#1d4d3e;color:white}a:hover{text-decoration:underline}summary{cursor:pointer;font-weight:600}
.shelf{display:flex;flex-wrap:wrap;gap:8px;margin:12px 0 0}
.shelf a,.pill{display:inline-block;border:1px solid #d5ddd2;border-radius:9px;background:#f5f6ed;padding:6px 11px;text-decoration:none}
.pill{font-size:13px;padding:4px 10px;margin:2px 2px 0 0}.warn{color:#87442d;background:#fff2e6;border-color:#e2bfae}
article{padding:15px 0;border-top:1px solid #dde2d9;margin-top:12px}
blockquote{margin:12px 0;padding:4px 16px;border-left:3px solid #b88050;color:#30382e;white-space:pre-wrap}
code,summary,blockquote,p,h3{overflow-wrap:anywhere}code{font-size:13px}summary{padding:6px 0}
.times{margin-top:15px;display:flex;gap:12px;flex-wrap:wrap}
.times a{display:block}.times div{flex:1 1 175px}
@media(max-width:550px){main{padding-top:26px}nav a{text-align:center;font-size:14px}}
"""
NAMES = {"baseline": "First visit", "month1": "One month", "month3": "Three months"}


def page(title, body):
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>Written · {h(title)}</title><style>{CSS}</style>
<main><header><div class="tag">Written &nbsp; / &nbsp; Private research</div><small>Researcher only · v0.2</small></header>
<h1>{h(title)}</h1>{body}</main></html>"""


def quote(text):
    return f'<blockquote dir="auto">{h(text)}</blockquote>' if text.strip() else ""


def pill(text, warn=False):
    return f'<span class="pill {"warn" if warn else ""}">{h(str(text).replace("_", " "))}</span>'


def notebook(folder):
    ready = (folder / "model/case.sqlite3").exists()
    if not (folder / "responses.sqlite3").exists():
        return
    with session(folder) as db:
        context = latest(db)
        interview, signals = _current(db)
        reply = latest(db, interview["packet_id"]) if interview else None
        versions = db.execute(
            "SELECT count(*) FROM research.context_answer"
        ).fetchone()[0]
    body = ['<a href="../../index.html">← Study overview</a>']
    if context:
        body.append(
            f"<section><h2>In their own words</h2><small>Exposure timing · {h(context['timing'])} &nbsp; / &nbsp; {versions} saved version(s)</small>"
        )
        body.append(quote(context["original"]))
        for key, text in context["reflection"].items():
            if text.strip():
                body.append(f"<h4>{h(key.title())}</h4>{quote(text)}")
        if context["topics"].strip():
            body.append("<h4>Topics they listed</h4>" + quote(context["topics"]))
        body.append("</section>")
    if ready:
        m = read(folder / "model/benchmark.json")
        r = m["research"]
        obs = m["all"]
        desc = (
            "Revisit of frozen claims"
            if r["operation"] == "revisit"
            else "Frozen ranking"
        )
        body.append(f"""<section><h2>{desc}</h2><p>{obs["confirmed"]} confirmed · {obs["false"]} false · {obs["unjudged"]} without a current binary judgment</p>
        <p>{m["edited_claims"]} corrections · {m["added_claims"]} additions · {m["all_priorities"]} starred</p>
        <p>{r["high_rank_low_rating"]} top-ten suggestions rated 1–2 · {r["lower_rank_high_rating"]} below the top ten rated 4–5</p>
        <details><summary>Versions and evidence coverage</summary>
        <p>{h(m["model"])} · {h(m["model_version"])} · {h(m["snapshot"])}</p>
        <p>Weights <code>{h(m["weights_sha256"] or "Not recorded in this historical run")}</code></p>
        <p>Benchmark <code>{h(m["benchmark_id"])}</code></p><a href="model/benchmark.json">View metrics</a></details></section>""")
    if interview:
        topics = {t["id"]: t for t in interview["topics"]}
        if r.get("prior_wave"):
            body.append(
                f"<section><h2>Since the previous visit</h2><p>{len(r['changes'])} topics with changed answers. Only matching, explicitly reviewed topics are compared.</p>"
            )
            for key, changes in r["changes"].items():
                body.append(f'<h4 dir="auto">{h(topics[key]["label"])}</h4>')
                for field, (old, new) in changes.items():
                    body.append(pill(f"{field.title()} · {old} → {new}"))
            body.append("</section>")
        answers = {a["id"]: a for a in (reply or {}).get("answers", [])}
        links = (reply or {}).get("connections", [])
        body.append(
            f'<section><h2>Connections</h2><p class="note">{len(links)} reported · Origin and verdict are reported by the participant. Each account applies to this person only.</p>'
        )
        for link in links:
            labels = " · ".join(h(topics[k]["label"]) for k in link["topics"])
            body.append(
                f'<article><h3 dir="auto">{labels}</h3>{pill(link["origin"])} {pill(link["verdict"])}{quote(link["explanation"])}</article>'
            )
        body.append(
            f"</section><section><h2>Interview notes</h2><p>Questions are selected from the review. A suggested gap still needs a participant judgment.</p><p>{len(answers)} answered · {r['archived_responses']} earlier response snapshots retained</p>"
        )
        for key in dict.fromkeys([*answers, *interview["queue"]]):
            topic = topics[key]
            body.append(
                f'<article><h3 dir="auto">{h(topic["label"])}</h3><p>{h(topic["prompt"])}</p>'
            )
            if key in answers:
                item = answers[key]
                body.append(quote(item["explanation"]))
                for field in (
                    "accuracy",
                    "relationship",
                    "importance",
                    "time",
                    "engagement",
                    "conversation",
                ):
                    if item[field]:
                        body.append(pill(field.title() + " · " + str(item[field])))
                body.append(
                    "<p>"
                    + "".join(pill(e, True) for e in item["errors"])
                    + "</p>"
                    + quote(item["other"])
                )
                if key in r["conflicting_answers"]:
                    body.append(pill("Review and interview differ", True))
            else:
                body.append('<p class="note">Unanswered</p>')
            body.append(
                "<details><summary>Why this was raised</summary>"
                + "".join(pill(s) for s in signals[key])
            )
            for c in topic["evidence"]:
                body.append(
                    f"<p><small>{h(c['source'])} · {h(c['action'])} · {h(c['date'] or 'Undated')} · {h(c['id'])}</small></p>"
                    + quote(c["context"])
                )
            body.append("</details></article>")
        body.append("</section>")
    elif not context:
        body.append("<p>Waiting for the first returned form.</p>")
    publish(
        folder / "notebook.html",
        page(folder.parent.name + " · " + NAMES[folder.name], "".join(body)),
    )


def _plus(day, months):
    year, m = divmod(day.year * 12 + day.month - 1 + months, 12)
    return day.replace(
        year=year, month=m + 1, day=min(day.day, calendar.monthrange(year, m + 1)[1])
    )


def overview(root):
    locked = (root / "evaluation-lock.json").exists()
    blocks = []
    summary = []
    groups = {}
    for n in SLOTS:
        participant = person(n)
        baseline = location(root, n, "baseline")
        groups.setdefault(role(n), []).append(n)
        start = None
        for w in WAVES:
            folder = location(root, n, w)
            if (
                not (folder / "responses.sqlite3").exists()
                and not (folder / "model/case.sqlite3").exists()
            ):
                continue
            url = f"{participant}/{w}"
            with session(folder) as db:
                context = latest(db)
                metrics = db.execute(
                    "SELECT payload FROM research.benchmark ORDER BY rowid DESC LIMIT 1"
                ).fetchone()
                if w == "baseline":
                    record = db.execute(
                        "SELECT received FROM research.context_answer ORDER BY rowid LIMIT 1"
                    ).fetchone()
                    if record:
                        start = date.fromisoformat(record[0][:10])
            if not metrics and not context:
                continue
            controls = f'<a href="{url}/context.html">1 · Description</a>'
            counts = "Description received · Awaiting predictions"
            if metrics:
                m = json.loads(metrics[0])
                r = m["research"]
                summary.append(
                    {
                        k: m[k]
                        for k in (
                            "participant_id",
                            "benchmark_id",
                            "model_version",
                            "all",
                            "written",
                            "original",
                            "by_sample",
                            "research",
                        )
                    }
                )
                controls += (
                    f'<a href="{url}/model/review.html" class="primary">2 · Review</a>'
                )
                if r["interview_id"]:
                    controls += f'<a href="{url}/interview.html">3 · Interview</a>'
                desc = "Description received" if context else "Awaiting description"
                counts = f"{m['by_kind']['interest']['total']} interests · {m['by_kind']['experience']['total']} experiences · {desc}"
                counts += f"</p><p>{m['all']['confirmed'] + m['all']['false']} original claims judged · {r['answers']} interview answers · {r['connections']} connections"
                if r["operation"] == "revisit":
                    counts += " · Same predictions revisited"
            controls += f'<a href="{url}/notebook.html">Research notes</a>'
            follow = ""
            if w == "baseline" and (baseline.parent / "month1/context.html").exists():
                follow = '<details style="margin-top:15px"><summary>Follow-up forms</summary><div class="times">'
                for wave, delta in [("month1", 1), ("month3", 3)]:
                    due = (
                        _plus(start, delta).isoformat()
                        if start
                        else "Date set after first description arrives"
                    )
                    follow += f'<div><a href="{participant}/{wave}/context.html">{NAMES[wave]}</a><small>{due}</small></div>'
                follow += "</div></details>"
            blocks.append(
                f'<section><div class="tag">{role(n)} · {NAMES[w]}</div><h2>{participant}</h2><p>{counts}</p><nav>{controls}</nav>{follow}</section>'
            )
    intro = """<p>Give each participant their own description form before opening the predictions. Import the returned files locally. The interview appears after the first review answers arrive.</p>
<p class="note">Keep this index and research notes private. Only share each person's individual forms.</p>"""
    if (root / "Synthetic interview.html").is_file():
        intro += '<nav><a href="Synthetic%20interview.html">Try the synthetic interview →</a></nav>'
    names = {
        "discovery": "Explore the first five cases",
        "refinement": "Refine the questions",
        "development": "Develop the model",
        "evaluation": "Independent evaluation",
    }
    forms = [
        "<section><h2>First visits</h2><p>Numbered slots are blank forms. A slot counts as a case only after data arrives.</p>"
    ]
    for group, nums in groups.items():
        forms.append(f"<h4>{names[group]}</h4>")
        if group == "evaluation" and not locked:
            forms.append(
                "<small>Slots 21–30 await a frozen evaluation protocol.</small>"
            )
        else:
            forms.append(
                '<div class="shelf">'
                + "".join(
                    f'<a href="{person(n)}/baseline/context.html">{person(n)}</a>'
                    for n in nums
                )
                + "</div>"
            )
    forms.append(
        '</section><footer>Written Model v0.1 · Research v0.2 · <a href="study-summary.json">All benchmark snapshots in use</a></footer>'
    )
    publish(
        root / "study-summary.json", encode({"protocol": PROTOCOL, "cases": summary})
    )
    publish(root / "index.html", page("Profile study", intro + "".join(blocks + forms)))
