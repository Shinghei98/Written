"""Private offline review of caller-supplied topic decisions and frozen claims."""
from base64 import b64encode
from hashlib import sha256
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile


_GROUPS = {"inferred": "Inferred", "ask": "Ask", "hold": "On hold", "reject": "Rejected"}
_TIERS = {"independent": "Independent", "subordinate": "Subordinate", "descriptor": "Descriptor"}
_DIMENSIONS = {
    "specificity": "Specificity", "independence": "Independence", "commitment": "Commitment",
    "persistence": "Persistence", "diversity": "Diversity", "rival": "Rival explanation",
}


def _text(value):
    if not isinstance(value, str):
        raise ValueError("Expected report text")
    return escape(value)


def _count(n, noun):
    return f"{n} {noun}" + ("" if n == 1 else "s")


def _claim(row):
    events = row["event_count"]
    if type(events) is not int or events < 0:
        raise ValueError("Invalid event count")
    if not all(isinstance(row[k], list) and row[k] for k in ("sources", "ids")):
        raise ValueError("Incomplete claim citations")
    known = _count(events, "known event") if events else "Event count unknown"
    sources = ", ".join(map(_text, row["sources"]))
    original = "".join(f" · {_text(row[key])}" for key in ("kind", "confidence") if key in row)
    ids = " ".join(f"<code>{_text(key)}</code>" for key in row["ids"])
    return f"""<li><strong>Rank {row['rank']} · {_text(row['label'])}</strong>
    <p class="meta">{sources} · {known}{original}</p><p>{_text(row['reason'])}</p>
    <p><b>Alternative</b> {_text(row['alternative'])}</p>
    <p><b>Evidence IDs</b> {ids}</p></li>"""


def _classification(d):
    parts = []
    if "tier" in d:
        tier = d["tier"]
        if not isinstance(tier, str) or tier not in _TIERS:
            raise ValueError("Invalid topic tier")
        label = _TIERS[tier]
        if d["status"] == "hold":
            if tier == "subordinate":
                label += " · Kept internally under a broader topic"
            elif tier == "independent" and d["strength"] in ("weak", "none"):
                label += " · Needs more evidence"
        parts.append(f'<strong class="tier {tier}">{label}</strong>')
    if "family" in d and d["family"] != "":
        parts.append(f'<b>Family</b> {_text(d["family"]).replace("_"," ")}')
    for key, label in (("parents", "Broader topics"), ("links", "Related details")):
        values = d.get(key, [])
        if not isinstance(values, list):
            raise ValueError(f"Invalid topic {key}")
        if values:
            parts.append(f'<b>{label}</b> {", ".join(map(_text, values))}')
    return '<p class="classification">' + " · ".join(parts) + "</p>" if parts else ""


def _dimensions(values):
    if not isinstance(values, dict) or values.keys() - _DIMENSIONS.keys():
        raise ValueError("Invalid evidence dimensions")
    items = []
    for key, label in _DIMENSIONS.items():
        if key not in values:
            continue
        level = values[key]
        if level not in ("low", "medium", "high", "unknown"):
            raise ValueError("Invalid evidence rating")
        if key == "rival" and level == "high":
            level = '<strong class="warning">high · weakens support</strong>'
        items.append(f"<div><dt>{label}</dt><dd>{level}</dd></div>")
    return '<dl>' + "".join(items) + "</dl>" if items else ""


def _topic(d, by_rank):
    refs, members = d["refs"], d["members"]
    for ranks in (refs, members):
        if (any(type(n) is not int or n not in by_rank for n in ranks)
                or len(set(ranks)) != len(ranks)):
            raise ValueError("Unknown or repeated claim rank")
    if not set(refs).issubset(members) or bool(refs) != (d["strength"] != "none"):
        raise ValueError("Cited ranks inconsistent with the topic assessment")
    if type(d["valid"]) is not bool or d["strength"] not in ("strong", "moderate", "weak", "none"):
        raise ValueError("Invalid topic assessment")
    if (d["status"] == "ask") != bool(d["question"].strip()):
        raise ValueError("Only topics marked Ask must contain a question")

    question = f'<blockquote>{_text(d["question"])}</blockquote>' if d["status"] == "ask" else ""
    if d.get("gate"):
        question += f'<p><b>Follow-up after Yes</b> · {_text(d["gate"])}</p>'
    counts = d.get("counts")
    counts_html = ""
    if counts and counts["records"]:
        dates = "Undated"
        if counts["first"]:
            dates = _text(counts["first"])
            if counts["last"] != counts["first"]:
                dates += " to "+_text(counts["last"])
        actions = " · ".join(f"{_text(action)} × {n}" for action,n in counts["actions"].items())
        counts_html = (f'<p class="meta">{_count(counts["records"],"distinct record")} · '
                       f'{_count(counts["events"],"event ID")} · {dates}<br>{actions}</p>')
    # Do not expose other candidates' text, source labels or IDs as supporting evidence.
    evidence = "No cited claims"
    if refs:
        cited = "".join(_claim(by_rank[n]) for n in refs)
        evidence = (f'<details><summary>{_count(len(refs), "cited claim")}</summary>'
                    f'<ul>{cited}</ul></details>')
    other = len(members) - len(refs)
    unused = f'<small>{_count(other, "uncited candidate")} omitted</small>' if other else ""
    rationale = (
        ("What the evidence shows", d["reason"]), ("Independent choices", d.get("basis", "")),
        ("Removal test", d.get("removal", "")), ("Other reading", d["rival"]),
        ("Taxonomy fit", d.get("eligibility", "")), ("Verification rationale", d["why"]),
        ("Evidence rule", d["rule"] if d.get("rule") and d["rule"] not in d["why"] else ""),
    )
    support = "".join(f"<p><b>{label}</b> {_text(value)}</p>" for label, value in rationale if value != "")
    return f"""<article id="topic-{d['id']}">
    <h3><span>#{d['id']}</span> {_text(d['subject'])}</h3>{_classification(d)}{question}
    <p class="meta">Recognizable interest · {'Yes' if d['valid'] else 'No'} &nbsp; / &nbsp;
      Evidence · {_text(d['strength'])} &nbsp; / &nbsp; Verification value · {_text(d['value'])}</p>
    {_dimensions(d.get('dimensions', {}))}{support}
    <footer>{counts_html}{evidence}{unused}</footer></article>"""


def _digest(content):
    return b64encode(sha256(content.encode()).digest()).decode()


def generate(out: Path, decisions: list, rows: list, changes: list, *, overview=()):
    """Write one private file. The caller checks permissions and locks decisions first."""
    by_rank = {}
    for row in rows:
        rank = row["rank"]
        if type(rank) is not int or rank < 1 or rank in by_rank:
            raise ValueError("Invalid frozen claim rank")
        by_rank[rank] = row

    groups = {key: [] for key in _GROUPS}
    seen = set()
    for d in decisions:
        if type(d["id"]) is not int or d["id"] in seen or d["status"] not in groups:
            raise ValueError("Invalid or duplicate topic decision")
        seen.add(d["id"])
        groups[d["status"]].append(_topic(d, by_rank))
    groups["changes"] = [
        f"""<article id="change-{n}"><h3>Change {n}</h3><p><b>Before</b> {_text(change['before'])}</p>
        <p><b>After</b> {_text(change['after'])}</p><p>{_text(change['note'])}</p></article>"""
        for n, change in enumerate(changes, 1)
    ]
    buttons = [f'<button value="all" aria-pressed="true">All topics · {len(decisions)}</button>']
    tiers = {d["tier"] for d in decisions if "tier" in d}
    tier_filter = ""
    if len(tiers) > 1:
        options = "".join(f'<option value="{key}">{label}</option>'
                          for key, label in _TIERS.items() if key in tiers)
        tier_filter = (f'<select aria-label="Filter by tier"><option value="">All tiers</option>'
                       f'{options}</select>')
    sections = []
    for key, label in {**_GROUPS, "changes": "Comparison"}.items():
        title = f"{label} · {len(groups[key])}"
        buttons.append(f'<button value="{key}" aria-pressed="false">{title}</button>')
        hint = "<p>Earlier topics were compared after the decisions were locked.</p>" if key == "changes" else ""
        if len(groups[key]) > 1:
            if key == "changes":
                links = "".join(f'<a href="#change-{n}">{n} · {_text(c["before"])}</a>'
                                for n, c in enumerate(changes, 1))
            else:
                links = "".join(f'<a href="#topic-{d["id"]}">{_text(d["subject"])}</a>'
                                for d in decisions if d["status"] == key)
            hint += f'<nav aria-label="{label}">{links}</nav>'
        sections.append(f'<section id="{key}"><h2>{title}</h2>{hint}{"".join(groups[key])}</section>')
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
form-action 'none'; connect-src 'none'; style-src 'sha256-{_digest(_STYLE)}'; script-src 'sha256-{_digest(_SCRIPT)}'">
<title>Written · Private topic review</title><style>{_STYLE}</style></head>
<body><main><header>Written &nbsp; / &nbsp; Private · Offline</header><h1>Topic review</h1>
{''.join(f'<p>{_text(sentence)}</p>' for sentence in overview)}
<p>This review uses {len(rows):,} frozen claims. Only inferred topics enter the draft.
Questions are proposals. Topics on hold can include details kept under broader interests.
Verification value estimates how useful an answer would be if the interest were uncertain.</p>
<p>Expand a citation to see its original claim, sources and evidence IDs.
Claims may share events, so their counts can overlap.</p>
<div id="controls" hidden>
<div role="group" aria-label="Review by decision">{''.join(buttons)}{tier_filter}</div>
<input type="search" aria-label="Search this view" placeholder="Search topics, sources or evidence IDs"
       autocomplete="off" autocorrect="off" spellcheck="false">
<output aria-live="polite"></output></div>
{''.join(sections)}</main><script>{_SCRIPT}</script></body></html>"""

    # Replace atomically so even a previously shared destination never exposes the new content.
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    report = NamedTemporaryFile(mode="w", encoding="utf-8-sig", dir=out.parent, delete=False)
    temp = Path(report.name)
    try:
        with report as f:
            f.write(page)
        temp.replace(out)
    finally:
        temp.unlink(missing_ok=True)


_STYLE = """
* {box-sizing:border-box}
[hidden] {display:none!important}
body {margin:auto;max-width:54rem;background:#f8f7f2;color:#1e322e;font:16px/1.52 system-ui,sans-serif}
main {padding:2rem 5%;overflow-wrap:anywhere}
h1,h2 {font:normal 2.6rem/1.1 Georgia,serif;margin:1rem 0}
h2 {font-size:1.8rem;margin-top:2rem;color:var(--accent)}
#inferred {--accent:#216548} #ask {--accent:#275e91} #hold {--accent:#82530e} #reject {--accent:#874443}
#changes {--accent:#4b536a}
h3 {font-size:1.22rem;margin:0}
p {margin:.45rem 0}
header,.meta,small,output,h3 span {color:#52645e;font-size:.88rem}
header,b {font-weight:650}
#controls {background:#f8f7f2;padding-top:1rem}
@media (min-width:46rem) and (min-height:40rem) {#controls {position:sticky;top:0}}
[role=group] {display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:.8rem}
button,input,select {border:1px solid #bbc6bf;border-radius:.6rem;background:white;color:inherit;font:inherit;padding:.5rem .72rem}
button,select {font-size:.9rem;cursor:pointer}
button[aria-pressed=true] {color:white;background:#214d41}
input {width:100%} output {display:block;margin:.4rem 0}
article {background:white;border:1px solid #dfe4df;border-left:4px solid var(--accent,#637771);
         border-radius:.65rem;margin:.8rem 0;padding:1.15rem;scroll-margin-top:12rem}
nav {display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:1rem;max-height:12rem;overflow:auto}
nav a {display:inline-block;padding:.3rem .55rem;border-radius:.35rem;font-size:.88rem;
       background:white;color:var(--accent);text-decoration:none;border:1px solid #dfe4df}
nav a:hover {text-decoration:underline}
article:target {outline:2px solid var(--accent)}
blockquote {background:#edf5fa;margin:.6rem 0;padding:.7rem 1rem;border-radius:.45rem}
.meta {margin:.65rem 0}
.classification {font-size:.9rem}
.tier {display:inline-block;padding:.2rem .45rem;border-radius:.35rem;background:#edf2ee;color:#24574a}
.subordinate {background:#edf5fa;color:#275e91}
.descriptor {background:#f0eef6;color:#54446e}
dl {display:grid;grid-template-columns:repeat(auto-fit,minmax(min(11rem,100%),1fr));
    gap:.45rem;background:#f8f7f2;padding:.7rem;border-radius:.45rem;font-size:.9rem}
dt {color:#52645e}
dd {margin:0;font-weight:600}
.warning {color:#874443}
footer {border-top:1px solid #dde2de;margin-top:.9rem;padding-top:.7rem}
summary {cursor:pointer;color:#24574a;font-weight:600}
ul {padding-left:1.3rem} li {margin-top:1rem}
code {display:inline-block;max-width:100%;background:#edf2ee;padding:.1rem .35rem;border-radius:.3rem}
"""


_SCRIPT = """
const buttons = document.querySelectorAll('button'), search = document.querySelector('input');
const tier = document.querySelector('select');
const expanded = new Set();
let view = 'all';
function update() {
  const query = search.value.trim().toLowerCase();
  if (tier) tier.hidden = view === 'changes';
  const selected = tier && !tier.hidden ? tier.value : '';
  for (const details of expanded) details.open = false;
  expanded.clear();
  let shown = 0;
  for (const button of buttons) button.setAttribute('aria-pressed', button.value === view);
  for (const section of document.querySelectorAll('section')) {
    const active = view === 'all' ? section.id !== 'changes' : section.id === view;
    const nav = section.querySelector('nav');
    if (nav) nav.hidden = Boolean(query || selected);
    let matches = 0;
    for (const card of section.querySelectorAll('article')) {
      card.hidden = !active || (selected && !card.querySelector('.tier')?.classList.contains(selected))
                    || !card.textContent.toLowerCase().includes(query);
      if (!card.hidden) {
        matches++;
        const details = card.querySelector('details');
        if (query && details && !details.open && details.textContent.toLowerCase().includes(query)) {
          details.open = true;
          expanded.add(details);
        }
      }
    }
    section.hidden = !matches;
    shown += matches;
  }
  document.querySelector('output').textContent = shown ? shown + ' shown' : 'No matches in this view';
}
function filter() {
  update();
  const endOfIntro = controls.previousElementSibling.getBoundingClientRect().bottom;
  if (endOfIntro < 0) window.scrollBy(0, endOfIntro);
}
const controls = document.getElementById('controls');
for (const button of buttons) button.addEventListener('click', () => { view = button.value; filter(); });
search.addEventListener('input', filter);
if (tier) tier.addEventListener('change', filter);
update();
controls.hidden = false;
"""
