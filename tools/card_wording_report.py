"""Render a private, offline comparison of already permission-checked card wording."""
from __future__ import annotations

from base64 import b64encode
from collections import Counter
from hashlib import sha256
from html import escape


_STATUSES = ("removed", "merged", "reworded", "unchanged", "added", "answered")


def _text(value):
    return escape(str(value)) if value is not None else ""


def _evidence(index, records):
    if not records:
        return '<small>No evidence linked</small>'
    links, items = [], []
    for n, record in enumerate(records, 1):
        # Keep even duplicate IDs local to this row. Never construct a URL from input.
        target = f"ev-{index}-{n}"
        key = _text(record["id"])
        links.append(f'<a href="#{target}">{key}</a>')
        items.append(
            f'<li id="{target}" tabindex="-1"><b>{key}</b> · {_text(record["source"])}'
            f' · {_text(record["action"])}<p dir="auto">{_text(record["context"])}</p></li>'
        )
    return (
        f'<div class="links"><small>Evidence ({len(records)})</small> {" ".join(links)}</div>'
        f'<details><summary>Inspect evidence</summary><ul>{"".join(items)}</ul></details>'
    )


def _card(index, row):
    status = row["status"]
    if status not in _STATUSES:
        raise ValueError("Unrecognized card status")
    risk = '<strong>Specific interest at risk</strong>' if row["risk"] else ""
    return f"""
<article data-status="{status}" data-risk="{int(bool(risk))}">
  <h2><small>#{index}</small> {status.title()} {risk}</h2>
  <div class="pair">
    <div><small>Before</small><p dir="auto">{_text(row["before"]) or "—"}</p></div>
    <div><small>After</small><p dir="auto">{_text(row["after"]) or "—"}</p></div>
  </div>
  <p class="reason" dir="auto">{_text(row["reason"])}</p>
  {_evidence(index, row["evidence"])}
</article>"""


def report(data: dict) -> str:
    """Return HTML for the caller to save privately with encoding='utf-8-sig'."""
    counts, rows = data["counts"], data["rows"]
    totals = "".join(
        f'<div><dt>{name.title()}</dt><dd>{counts[name]:,d}</dd></div>'
        for name in ("before", "after", "answered")
    )
    per_status = Counter(row["status"] for row in rows)
    filters = "".join(
        f'<button type="button" data-filter="{name}" aria-pressed="false">'
        f'{name.title()} <b>{per_status[name]:,}</b></button>'
        for name in _STATUSES
    )
    risks = sum(bool(row["risk"]) for row in rows)
    cards = "".join(_card(i, row) for i, row in enumerate(rows, 1))
    script_hash = b64encode(sha256(_SCRIPT.encode()).digest()).decode()
    return f"""<!doctype html>
<html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex,nofollow">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none';
  form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{script_hash}'">
<title>Written · Private card comparison</title>
<style>{_STYLE}</style></head>
<body><main>
<header>
  <div><small>Written · Private · Offline</small><h1>Card wording</h1></div>
  <dl>{totals}</dl>
</header>
<p>Each original card counts once. Several cards can merge into one, so the same wording
may appear in multiple After columns. Added cards have their own rows.</p>
<section aria-label="Filter comparison">
  <div class="controls" role="group" aria-label="Card status">
    <button type="button" data-filter="" aria-pressed="true">All <b>{len(rows):,}</b></button>
    {filters}
  </div>
  <div class="controls">
    <input type="search" id="query" aria-label="Search cards, reasons and evidence"
           placeholder="Search cards, reasons or evidence" autocomplete="off" spellcheck="false">
    <label><input type="checkbox" id="risk"> Specific interest at risk ({risks:,})</label>
    <button type="button" id="clear">Clear filters</button>
  </div>
  <p role="status" id="result">{len(rows):,} rows</p>
  <noscript>Filtering requires JavaScript. All cards and evidence are available below.</noscript>
</section>
{cards}
</main><script>{_SCRIPT}</script></body></html>"""


_STYLE = """
*{box-sizing:border-box}
body{margin:0;color:#203731;background:#f5f5ef;font:16px/1.5 system-ui}
main{max-width:1060px;margin:auto;padding:clamp(16px,4vw,40px);overflow-wrap:anywhere}
header,dl,.controls,h2,.links{display:flex;align-items:center;flex-wrap:wrap;gap:8px}
header{justify-content:space-between;border-bottom:1px solid #bdcec5;padding-bottom:16px}
h1,dd{margin:0;font:normal clamp(32px,5vw,46px) Georgia,serif}
small,dt{font:600 12px system-ui;color:#50675f;letter-spacing:.07em;text-transform:uppercase}
dl{margin:0;gap:24px}dd{font-size:28px}
button,input{font:inherit;accent-color:#285a49}
button,input[type=search]{background:white;border:1px solid #a7bab0;border-radius:9px;
  color:inherit;padding:8px 12px}
button,label,summary{cursor:pointer}
button:hover{border-color:#285a49}
button[aria-pressed=true]{color:white;background:#285a49;border-color:#285a49}
button b{margin-left:4px}
input[type=search]{flex:1 1 290px;min-width:0}
label{padding:6px}
section,article{margin:14px 0}
.controls,#result{margin:10px 0;font-size:14px}
article{background:white;padding:clamp(14px,3vw,24px);border:1px solid #d8e1db;border-radius:14px}
article[data-risk="1"]{border-left:4px solid #b8661b}
strong{color:#804208;background:#fff0d9;border-radius:6px;padding:3px 8px;font-size:13px}
h2{font-size:16px;margin:0 0 12px}
.pair{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.pair div{background:#f6f6f3;border-radius:8px;padding:12px}
.pair div+div{background:#eff6f1}
article p{margin:0;white-space:pre-wrap}
.pair p{font:20px/1.4 Georgia,serif;margin-top:4px}
.reason{margin:12px 0;color:#455851}
.links,details{font-size:14px}
a,summary{color:#1d604e;text-underline-offset:3px}
summary{margin-top:8px}
ul{padding:0;list-style:none}
li{padding:12px;border-top:1px solid #d8e1db;scroll-margin:15vh}
li:target{background:#fff2df}
@media(max-width:660px){.pair{grid-template-columns:1fr}.controls{gap:6px}}
"""

def comparison(source, deck, answered, *, include_answered=False):
    """Compare the pre-refresh queue. Saved answers are never read or displayed."""
    original = {q["id"]: q for q in source["questions"]}
    review = deck["decisions"]
    block = set(deck.get("excluded_evidence_ids", ()))
    evidence = {e["id"]:e for e in source["evidence"] if e["id"] not in block}
    visible = {q["id"]:q for q in deck["questions"]
               if q["id"] not in answered and answered.isdisjoint(q["originals"])}
    counts = Counter(review[k]["target"] for k in original
                     if k not in answered and review[k]["target"] in visible)
    rows = []
    for k,old in original.items():
        if k in answered and not include_answered:
            continue
        d = review[k]
        destination = d["target"]
        new = visible.get(destination)
        reason = d["why"]
        if k in answered:
            status = "answered"
            proposed = next((q["question"] for q in deck["questions"] if q["id"]==destination), None)
            if proposed and proposed!=old["question"]:
                reason = f"Already answered. The proposed wording was “{proposed}” Your answer stays with the original. " + reason
            else:
                reason = "Already answered. The original response stays saved. " + reason
        elif new is None:
            status = "removed"
            if destination:
                reason = "An earlier answer already covers a member of this group. " + reason
        elif counts[destination] > 1:
            status = "merged"
        elif new["question"] == old["question"]:
            status = "unchanged"
        else:
            status = "reworded"
        # Don't quote an excluded source or paste an entire assistant report.
        records = []
        for ref in old["evidence_ids"]:
            if ref not in evidence:
                continue
            e = evidence[ref]
            detail = e["context"]
            if e["action"] == "Unverified AI interpretation":
                detail = "Secondhand description withheld."
            if e.get("date"):
                detail = str(e["date"]) + " · " + detail
            records.append(dict(id=ref,source=e["source"],action=e["action"],context=detail))
        rows.append(dict(before=old["question"],after=new["question"] if new else "",
                         status=status,reason=reason,evidence=records,
                         risk=status not in ("unchanged","answered") and bool(d["risk"])))
    return dict(counts=dict(before=len(original.keys()-answered),after=len(visible),
                            answered=len(set(original).intersection(answered))),rows=rows)


_SCRIPT = """
const query = document.querySelector('#query'), risk = document.querySelector('#risk');
const filters = document.querySelectorAll('[data-filter]');
const normalize = s => s.normalize('NFKC').toLowerCase().trim();
const rows = Array.from(document.querySelectorAll('article'), card => ({
  card, text: normalize(card.textContent)
}));
let statusFilter = '';
function update() {
  const term = normalize(query.value);
  let matches = 0;
  for (const {card, text} of rows) {
    card.hidden = (statusFilter && card.dataset.status !== statusFilter)
      || (risk.checked && card.dataset.risk !== '1') || !text.includes(term);
    if (!card.hidden) matches++;
  }
  for (const b of filters) b.setAttribute('aria-pressed', b.dataset.filter === statusFilter);
  document.querySelector('#result').textContent = matches
    ? 'Showing ' + matches + ' of ' + rows.length + ' rows' : 'No matching cards';
}
for (const b of filters) b.onclick = () => { statusFilter = b.dataset.filter; update(); };
query.oninput = risk.onchange = update;
document.querySelector('#clear').onclick = () => {
  query.value = statusFilter = '';
  risk.checked = false;
  update();
};
for (const link of document.querySelectorAll('.links a')) {
  link.onclick = () => { link.closest('article').querySelector('details').open = true; };
}
update();
"""
