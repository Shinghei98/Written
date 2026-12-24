"""Render a frozen, permission-filtered profile inventory as a local HTML file."""

from __future__ import annotations

from html import escape
import re


def _text(value: object) -> str:
    return escape(str(value), quote=True)


def _options(values: set[str], all_label: str) -> str:
    return f'<option value="">{all_label}</option>' + "".join(
        f'<option value="{_text(value)}">{_text(value)}</option>'
        for value in sorted(values, key=str.casefold)
    )


def _evidence(row: dict) -> str:
    fields = (
        ("Evidence ID", row["id"]),
        ("Source", row["source"]),
        ("Observed action", row["action"]),
        ("Date or range", row["date"] or "Unknown"),
        ("Event ID", row["event"] or "Unknown"),
    )
    metadata = "".join(
        f"<div><dt>{name}</dt><dd>{_text(value)}</dd></div>" for name, value in fields
    )
    if row.get("stable_id"):
        metadata += f'<div><dt>Source key</dt><dd>{_text(row["stable_id"])}</dd></div>'
    if row.get("mirror"):
        mirror = row["mirror"]
        metadata += (f'<div><dt>Also listed in Apple Music</dt><dd>{_text(mirror["id"])}'
                     f' · {_text(mirror["date"] or "Date unknown")} · {_text(mirror["context"])}</dd></div>')
    preview = ""
    if row.get("photo") and re.fullmatch(r"[PS]\d{4,}", row["id"]):
        path = "photos/" + row["id"] + ".jpg"
        preview = (f'<details><summary>Inspect image {_text(row["id"])}</summary>'
                   f'<a href="{path}"><img loading="lazy" style="max-width:100%;max-height:480px" '
                   f'src="{path}" alt="Source image {_text(row["id"])}"></a></details>')
    return (
        f'<article class="record" data-source="{_text(row["source"])}">'
        f"<dl>{metadata}</dl>"
        '<p class="field-label">Permitted context</p>'
        f'<p class="context">{_text(row["context"])}</p>{preview}'
        "</article>"
    )


def render_schedule(cards: list[dict]) -> str:
    """Preview actual packet rows, grouping mirrors and journey legs for audit."""
    events = {}
    for row in cards:
        if row["source"] in {"apple_calendar", "outlook_calendar", "personal_calendar"}:
            events.setdefault(row["event"] or row["id"], []).append(row)
    blocks = []
    for group in sorted(events.values(), key=lambda g: max(r["date"] or "" for r in g), reverse=True):
        blocks.append("<section>" + "".join(_evidence(r) for r in group) + "</section>")
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<meta name="robots" content="noindex,nofollow"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Written · Private calendar review</title><style>
body{{background:#f6f5ef;color:#192e28;margin:auto;padding:24px;max-width:960px;font:16px/1.5 system-ui}}
h1{{font:36px Georgia}}section{{margin:16px 0;background:white;border-radius:14px;padding:4px 20px;overflow-wrap:anywhere}}
article+article{{border-top:1px solid #c6d6d2}}dl{{display:flex;flex-wrap:wrap;gap:10px 22px}}
dd{{margin:0}}dt,.field-label{{font-size:13px;color:#546961;margin:0}}.context{{margin-top:4px}}
</style><main><strong>WRITTEN · PRIVATE</strong><h1>Calendar evidence</h1>
<p>Calendar records · {sum(map(len, events.values()))} &nbsp; Event groups · {len(events)}</p>
<p>These are the entries prepared for model review. Matching calendar copies and related flight legs
share a group. A scheduled entry alone cannot establish attendance.</p>
{''.join(blocks)}</main></html>"""


def _claim(claim: dict, index: int, evidence: dict[str, dict], *, term_label: str | None = None) -> str:
    cited = [evidence[evidence_id] for evidence_id in claim["ids"]]
    sources = sorted({row["source"] for row in cited}, key=str.casefold)
    count = claim["event_count"]
    events = ("1 known event" if count == 1 else f"{count} known events") if count else "Event count unknown"
    if count and any(not c["event"] for c in cited):
        events += " plus undated or ungrouped evidence"
    if claim.get("group_word"):
        events = f"{count} evidence group" + ("" if count == 1 else "s") if count else "Event count unknown"
        if count and any(not c["event"] for c in cited):
            events += " plus ungrouped records"
        families = claim.get("source_count", len(sources))
        events += f" · {families} source" + ("" if families == 1 else "s")
    grouped = ""
    if claim.get("grouped_signals"):
        children = "".join(
            f'<li>{_text(r["label"])} <small>· {_text(r["confidence"])} · {_text(", ".join(r["ids"]))}</small></li>'
            for r in claim["grouped_signals"]
        )
        grouped = ('<details><summary>Grouped signals</summary>'
                   '<p class="meta">These narrower readings were grouped during review. '
                   'They are not scored as separate findings.</p><ul>' + children + '</ul></details>')
    heading, label = "h3", claim["label"]
    if term_label is not None:
        relationship = (claim.get("ontology") or {}).get("action") or claim["kind"]
        relationship = relationship.replace("_", " ").capitalize()
        heading = "h4"
        label = relationship if label == term_label else f"{relationship} · {label}"
    return f'''
    <article class="claim" id="claim-{index}" tabindex="-1"
      data-kind="{_text(claim["kind"])}" data-confidence="{_text(claim["confidence"])}"
      data-families="{_text(claim.get("source_count",len(sources)))}" data-events="{_text(count or 0)}">
      <div class="tags">
        <span>{_text(claim["kind"])}</span><span>{_text(claim["confidence"])}</span>
      </div>
      <{heading}>{_text(label)}</{heading}>
      <p class="context">{_text(claim["reason"])}</p>
      <p class="meta">{_text(claim["id"])} · {_text(events)} ·
        Evidence score {_text(claim["score"])}/100 · {_text(", ".join(sources))}</p>
      {grouped}<details>
        <summary>Cited evidence ({len(cited)})</summary>
        {"".join(_evidence(row) for row in cited)}
      </details>
    </article>
    '''


def _term_inventory(terms: list, claims: list, anchors: dict, evidence: dict) -> str:
    """Use the frozen index without combining claims, witnesses or confidence."""
    blocks, used_claims, used_terms = [], set(), set()
    for position, term in enumerate(terms):
        tid, label, ids = term["term_id"], term["term_label"], term["claim_ids"]
        if (not isinstance(ids, list) or not ids or len(set(ids)) != len(ids)
                or not set(ids) <= anchors.keys() or used_claims.intersection(ids)):
            raise ValueError("Invalid claim references in the term inventory")
        used_claims.update(ids)
        if tid is None:
            if len(ids) != 1:
                raise ValueError("An unbound claim must stand alone")
            index = anchors[ids[0]]
            blocks.append(_claim(claims[index], index, evidence))
            continue
        if not isinstance(tid, str) or not tid or tid in used_terms or not isinstance(label, str) or not label.strip():
            raise ValueError("Invalid term heading")
        used_terms.add(tid)
        children = "".join(_claim(claims[anchors[cid]], anchors[cid], evidence, term_label=label) for cid in ids)
        blocks.append(f'<section class="term-group" aria-labelledby="term-{position}">'
                      f'<h3 id="term-{position}">{_text(label)}</h3>{children}</section>')
    if used_claims != anchors.keys() or len(claims) != len(used_claims):
        raise ValueError("Term inventory must cover every claim exactly once")
    return "".join(blocks)


def _comparison(comparison: dict, anchors: dict[str, int]) -> str:
    entries = []
    for row in comparison["rows"]:
        links = " · ".join(
            f'<a href="#claim-{anchors[claim_id]}">{_text(claim_id)}</a>'
            if claim_id in anchors else _text(claim_id)
            for claim_id in row["claim_ids"]
        )
        prior = (f'<span class="meta"> · Previous run {_text(row["prior_status"])}</span>'
                 if row.get("prior_status") else "")
        diagnostic = (f'<p class="meta">After freezing · {_text(row["diagnostic"])}</p>'
                      if row.get("diagnostic") else "")
        entries.append(
            f'<article class="evaluation" data-status="{_text(row["status"])}">'
            f'<p class="tag">{_text(row["status"])}{prior}</p>'
            f'<h3>{_text(row["label"])}</h3>'
            f'<p class="meta">{_text(row.get("reference", ""))}</p>'
            f'<p class="context">{_text(row["explanation"])}</p>'
            f'{diagnostic}<p class="meta">{links}</p></article>'
        )
    statuses = _options({row["status"] for row in comparison["rows"]}, "All statuses")
    names = []
    for row in comparison.get("music", []):
        links = " · ".join(
            f'<a href="#claim-{anchors[cid]}">{_text(cid)}</a>' for cid in row["claim_ids"]
        )
        names.append(
            f'<tr><td>{_text(row["name"])}</td><td>{_text(row["availability"])}<br>'
            f'<small>{_text(" · ".join(row["record_ids"]))}</small></td>'
            f'<td>{_text(row["status"])}<br>{links}</td><td>{_text(row["explanation"])}</td></tr>'
        )
    music = ""
    if names:
        music = f'''<details class="topics"><summary>Named artists and composers · {len(names)}</summary>
          <p>{_text(comparison.get("music_summary", ""))}</p>
          <div class="table"><table><thead><tr><th>Name</th><th>Available credit</th>
          <th>Prediction</th><th>Scope of match</th></tr></thead><tbody>{"".join(names)}</tbody></table></div></details>'''
    results = ""
    if comparison.get("benchmark"):
        comparison_rows = "".join(
            f'<tr><th>{_text(r["label"])}</th><td>{_text(r["old"])}</td><td>{_text(r["current"])}</td></tr>'
            for r in comparison["benchmark"]
        )
        results = ('<div class="table"><table><thead><tr><th>Reference outcome</th>'
                   '<th>Previous run</th><th>Expanded run</th></tr></thead>'
                   f'<tbody>{comparison_rows}</tbody></table></div>')
    return f'''
    <section class="comparison" id="comparison" aria-labelledby="comparison-title">
      <h2 id="comparison-title">Post-freeze evaluation</h2>
      <p class="context">{_text(comparison["summary"])}</p>
      {results}
      {music}
      <div class="filters">
        <label>Search evaluation <input id="evaluation-search" type="search"></label>
        <label>Status <select id="evaluation-status">{statuses}</select></label>
      </div>
      <p id="evaluation-count" class="meta" role="status"></p>
      <div>{"".join(entries)}</div>
    </section>
    '''


def _topics(sections: list, claims: list, anchors: dict) -> str:
    if not sections:
        return ""
    seen = []
    html = ['<section id="topics"><h2>Browse by topic</h2>',
            '<p class="meta">These headings organize the frozen claims. Each link opens the original finding.</p>']
    for section in sections:
        html.append(f'<details class="topics"><summary>{_text(section["section"])}</summary>')
        for group in section["groups"]:
            html.append(f'<h4>{_text(group["label"])}</h4><ul>')
            for cid in group["ids"]:
                seen.append(cid)
                c = claims[anchors[cid]]
                html.append(f'<li><a href="#claim-{anchors[cid]}">{_text(c["label"])}</a>'
                            f' <small>· {_text(cid)} · {_text(c["kind"])} · {_text(c["confidence"])}</small></li>')
            html.append("</ul>")
        html.append("</details>")
    if sorted(seen) != sorted(anchors):
        raise ValueError("Topic navigation must cover every claim exactly once")
    return "".join(html) + "</section>"


def _questions(rows: list[dict], claims: list[dict], anchors: dict, records: dict) -> str:
    """Preview factual prompts in queue order, linking to this run's claims and records."""
    items = []
    for row in rows:
        keys, ids = row["claim_ids"], row["evidence_ids"]
        if not keys or not ids or not set(keys) <= anchors.keys():
            raise ValueError("Missing question reference")
        cited = {eid for key in keys for eid in claims[anchors[key]]["ids"]}
        if not set(ids) <= cited:
            raise ValueError("Question evidence outside linked claims")
        links = " · ".join(f'<a href="#claim-{anchors[key]}">{_text(key)}</a>' for key in keys)
        sources = " · ".join(f'<a href="#record-{records[eid]}">{_text(eid)}</a>' for eid in ids)
        items.append(f'<li><strong>{_text(row["question"])}</strong>'
                     f'<p class="meta">Claims {links} &nbsp; Evidence {sources}</p></li>')
    preview = (f'<details class="topics"><summary>Preview questions ({len(items)})</summary>'
               f'<ol>{"".join(items)}</ol></details>' if items else
               '<p class="meta">There are no factual questions to review.</p>')
    return ('<section id="questions" aria-labelledby="questions-title">'
            f'<h2 id="questions-title">True or False</h2>{preview}</section>')


def render(report: dict, comparison: dict | None = None) -> str:
    """Return a standalone document. Only pass data eligible for private review."""
    claims = report["claims"]
    evidence = {row["id"]: row for row in report["evidence"]}
    anchors = {claim["id"]: index for index, claim in enumerate(claims)}
    showing_cards = "questions" in report and not report.get("summary")
    records = {key: index for index, key in enumerate(evidence)} if showing_cards else {}
    questions = _questions(report["questions"], claims, anchors, records) if showing_cards else ""
    question_link = '<a href="#questions">Questions</a>' if showing_cards else ""
    sources = _options({row["source"] for row in evidence.values()}, "All sources")
    kinds = _options({claim["kind"] for claim in claims}, "All claim types")
    confidence = _options({claim["confidence"] for claim in claims}, "All confidence levels")
    if "terms" in report:
        claim_html = _term_inventory(report["terms"], claims, anchors, evidence)
    else:
        claim_html = "".join(_claim(claim, index, evidence) for index, claim in enumerate(claims))
    inventory = []
    for key, row in evidence.items():
        anchor = f' id="record-{records[key]}" tabindex="-1"' if showing_cards else ""
        inventory.append(f'<li class="inventory-item"{anchor}>{_evidence(row)}</li>')
    inventory_html = "".join(inventory)
    local_images = "img-src 'self' file:; " if any(r.get("photo") for r in evidence.values()) else ""
    coverage = "".join(
        f"<div><dt>{_text(source)}</dt><dd>{_text(status)}</dd></div>"
        for source, status in sorted(report["coverage"].items(), key=lambda item: item[0].casefold())
    )
    comparison_link = '<a href="#comparison">Evaluation</a>' if comparison is not None else ""
    comparison_html = _comparison(comparison, anchors) if comparison is not None else ""
    result_link = ""
    if comparison and comparison.get("benchmark"):
        result_link = (f'<p class="context"><a href="#comparison">Compare with your {len(comparison["rows"])} reference entries</a>'
                       ' · <a href="locations.html">Separate iPhone location check</a></p>')
    topic_html = _topics((comparison or {}).get("topics", []), claims, anchors)
    topic_link = '<a href="#topics">Topics</a>' if topic_html else ""
    shortcut = " · ".join(
        f'<a href="#claim-{anchors[cid]}">{_text(cid)}</a>' for cid in report.get("summary_ids", [])
    )
    intro = ('<h1 id="profile-title">Private review</h1>' if showing_cards else
             '<h1 id="profile-title">Private profile draft</h1>\n'
             f'    <p class="context">{_text(report["summary"])}</p>\n    <p>{shortcut}</p>')
    totals = " · ".join(
        f"{sum(c['kind'] == kind for c in claims)} {kind}s"
        for kind in ("interest", "experience", "pattern")
    )
    source_rows = []
    for src in sorted({c["source"] for c in evidence.values()}):
        available = {c["id"] for c in evidence.values() if c["source"] == src}
        linked = [c for c in claims if available.intersection(c["ids"])]
        used = available.intersection(i for c in linked for i in c["ids"])
        alone = sum(set(c["ids"]) <= available for c in linked)
        source_rows.append(f"<tr><td>{_text(src)}</td><td>{len(used)} / {len(available)}</td>"
                           f"<td>{alone}</td><td>{len(linked) - alone}</td></tr>")
    return f'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; {local_images}style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Written · Private profile</title>
<style>{_CSS}</style>
</head>
<body>
<header class="top"><a href="#profile" class="wordmark">Written</a>
  <nav aria-label="Report">{question_link}{topic_link}<a href="#claims">Claims</a><a href="#inventory">Evidence</a>{comparison_link}</nav>
</header>
<main>
  <section class="hero" id="profile" aria-labelledby="profile-title">
    <p class="meta">{_text(report.get("model", ""))} · {_text(str(report.get("snapshot", ""))[:10])} UTC</p>
    {intro}
    <p><strong>{totals} · {len(evidence)} evidence cards</strong></p>
    {result_link}
    <details>
      <summary>Source coverage</summary>
      <div class="table"><table><thead><tr><th>Source</th><th>Cards cited / available</th>
        <th>Claims using only this source</th><th>Claims with other sources</th></tr></thead>
        <tbody>{"".join(source_rows)}</tbody></table></div>
      <p class="meta">A claim that uses several sources appears in each relevant row.</p>
      <dl>{coverage or "<div><dt>Coverage</dt><dd>Unknown</dd></div>"}</dl>
    </details>
    <p class="meta fingerprint">Run fingerprint · <code>{_text(report["fingerprint"])}</code></p>
  </section>
  {questions}{topic_html}
  <section id="claims" aria-labelledby="claims-title">
    <h2 id="claims-title">Claim inventory</h2>
    <p class="meta">Rank reflects strength of evidence. Ordering also gives smaller sources room.
      Scores are not probabilities. A recorded purchase documents an order. Personal use remains an inference.</p>
    <div class="filters">
      <label>Search claims <input id="claim-search" type="search"></label>
      <label>Type <select id="claim-kind">{kinds}</select></label>
      <label>Confidence <select id="claim-confidence">{confidence}</select></label>
      <label>Source <select id="claim-source">{sources}</select></label>
      <label>Evidence <select id="claim-coverage">
        <option value="">All evidence</option><option value="combined">Multiple sources</option>
        <option value="single">One source</option><option value="one">One known group</option>
        <option value="several">Several known groups</option><option value="unknown">Unknown grouping</option>
      </select></label>
    </div>
    <p id="claim-count" class="meta" role="status">{len(claims)} claims</p>
    {claim_html}
  </section>
  <section id="inventory" aria-labelledby="inventory-title">
    <h2 id="inventory-title">Complete evidence inventory</h2>
    <details>
      <summary>Browse {len(evidence)} evidence records</summary>
      <div class="filters">
        <label>Search evidence <input id="inventory-search" type="search"></label>
      </div>
      <p id="inventory-count" class="meta" role="status">{len(evidence)} records</p>
      <ul class="inventory">{inventory_html}</ul>
    </details>
  </section>
  {comparison_html}
</main>
<script>{_SCRIPT}{_REVEAL_RECORD if showing_cards else ""}</script>
</body>
</html>'''


_CSS = """
:root { color-scheme: light; --ink: #202c2a; --muted: #52605a; --line: #cdd5cc;
  --brand: #214d3c; --paper: #f7f8f3; --white: #fff; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--paper); color: var(--ink); font: 16px/1.55 system-ui, sans-serif; }
a { color: var(--brand); text-underline-offset: .2em; }
:focus-visible { outline: 3px solid #286c4a; outline-offset: 4px; }
.top, main { max-width: 70rem; margin: auto; padding-inline: clamp(1rem, 5vw, 4rem); }
.top { padding-block: 1rem; display: flex; flex-wrap: wrap; gap: .5rem 2rem;
  justify-content: space-between; align-items: baseline; }
.wordmark { font: bold 1.6rem Georgia, serif; text-decoration: none; }
.table { overflow-x:auto; }
table { border-collapse:collapse; width:100%; font-size:.9rem; margin-top:1rem; }
th, td { text-align:left; padding:.5rem; border-bottom:1px solid #c2cebf; }
.topics { margin:.65rem 0; background:#fff; padding:.8rem 1.15rem; border-radius:.7rem;
  border:1px solid var(--line); }
.topics h4 { margin:1rem 0 .25rem; }
.topics ul { padding-inline-start:1.15rem; margin:.25rem 0; }
.topics li { padding:.25rem 0; }
.topics small { color:var(--muted); }
nav { display: flex; gap: 1.2rem; flex-wrap: wrap; }
main { padding-bottom: 4rem; }
section { margin-top: 2.5rem; scroll-margin-top: 1rem; }
.hero, .comparison { background: #e9efe6; padding: clamp(1rem, 4vw, 2.5rem);
  border: 1px solid var(--line); border-radius: 1rem; }
.hero { margin-top: .8rem; }
.hero > .context { max-width: 56rem; font-size: 1.14rem; }
h1, h2, h3 { margin: 0; font: bold 2rem/1.12 Georgia, serif; overflow-wrap: anywhere; }
h1 { font-size: clamp(2.2rem, 7vw, 4rem); }
h3 { font-size: 1.45rem; }
p { margin: .65rem 0; }
.claim, .evaluation, #inventory > details { background: var(--white);
  border: 1px solid var(--line); border-radius: .7rem; padding: 1rem 1.2rem; margin-top: .7rem; }
.claim:target { border: 2px solid var(--brand); }
.term-group { margin-top: 1.5rem; }
.term-group .claim { margin-inline-start: .75rem; }
.term-group h4 { font: bold 1.15rem/1.3 Georgia, serif; margin: 0; overflow-wrap: anywhere; }
.tags { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: .65rem; }
.tags span, .tag { display: inline-block; color: var(--brand); background: #e9efe6;
  font-size: .82rem; font-weight: 650; border-radius: 1rem; padding: .1rem .65rem; }
.meta { color: var(--muted); font-size: .9rem; overflow-wrap: anywhere; }
.fingerprint { margin-bottom: 0; }
.context { white-space: pre-wrap; overflow-wrap: anywhere; }
.filters { display: grid; gap: .7rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 11rem), 1fr));
  margin-top: 1rem; }
label { min-width: 0; font-size: .88rem; font-weight: 650; }
input, select { display: block; width: 100%; min-height: 2.6rem; padding: .45rem;
  font: inherit; color: var(--ink); background: var(--white); border: 1px solid #85948a;
  border-radius: .35rem; }
summary { cursor: pointer; font-weight: 650; color: var(--brand); }
.record { border-left: 3px solid var(--line); margin: .8rem 0; padding: .45rem .8rem;
  background: var(--paper); }
dl { display: flex; gap: .65rem 1.25rem; flex-wrap: wrap; margin: .5rem 0; }
dl div { min-width: 0; }
dt, .field-label { color: var(--muted); font-size: .82rem; font-weight: 650; }
dd { margin: 0; overflow-wrap: anywhere; font-size: .9rem; }
.field-label + .context { margin-top: 0; }
.inventory { list-style: none; padding: 0; }
[hidden] { display: none !important; }
"""


_SCRIPT = """
function bindFilters(rows, controls, count, label, accepts, afterUpdate) {
  const update = () => {
    const visible = rows.filter(row => {
      row.hidden = !accepts(row);
      return !row.hidden;
    }).length;
    count.textContent = visible + " of " + rows.length + " " + label;
    if (afterUpdate) afterUpdate();
  };
  controls.forEach(control => control.addEventListener("input", update));
  update();
  return update;
}

const texts = new WeakMap();
function matches(row, input) {
  const token = input.value.trim().normalize('NFKC').toLowerCase();
  if (!token) return true;
  if (!texts.has(row)) texts.set(row, row.textContent.normalize('NFKC').toLowerCase());
  return texts.get(row).includes(token);
}
const matchesValue = (value, select) => select.value === "" || value === select.value;
const find = id => document.getElementById(id);

const search = find("claim-search");
const kind = find("claim-kind");
const confidence = find("claim-confidence");
const source = find("claim-source");
const coverage = find("claim-coverage");
function coverageMatches(row) {
  const sources = +row.dataset.families, groups = +row.dataset.events;
  return !coverage.value || ({combined:sources > 1, single:sources === 1,
    one:groups === 1, several:groups > 1, unknown:groups === 0})[coverage.value];
}
const claimControls = [search, kind, confidence, source, coverage];
const termGroups = [...document.querySelectorAll(".term-group")];
const updateClaims = bindFilters(
  [...document.querySelectorAll(".claim")], claimControls, find("claim-count"), "claims",
  row => (matches(row, search) || (row.parentElement.classList.contains("term-group")
    && matches(row.parentElement.querySelector("h3"), search)))
    && matchesValue(row.dataset.kind, kind)
    && matchesValue(row.dataset.confidence, confidence) && coverageMatches(row)
    && (source.value === "" || [...row.querySelectorAll(".record")]
      .some(record => record.dataset.source === source.value)),
  () => termGroups.forEach(group => { group.hidden = !group.querySelector(".claim:not([hidden])"); })
);

const inventorySearch = find("inventory-search");
bindFilters([...document.querySelectorAll(".inventory-item")], [inventorySearch],
  find("inventory-count"), "records", row => matches(row, inventorySearch));

const evaluationSearch = find("evaluation-search");
if (evaluationSearch) {
  const status = find("evaluation-status");
  bindFilters([...document.querySelectorAll(".evaluation")], [evaluationSearch, status],
    find("evaluation-count"), "rows",
    row => matches(row, evaluationSearch) && matchesValue(row.dataset.status, status));
}

function revealLinkedClaim() {
  const hash = window.location.hash;
  if (!/^#claim-[0-9]+$/.test(hash)) return;
  const target = find(hash.slice(1));
  if (!target) return;
  if (target.hidden) {
    claimControls.forEach(control => { control.value = ""; });
    updateClaims();
  }
  target.scrollIntoView();
  target.focus({preventScroll: true});
}

window.addEventListener("hashchange", revealLinkedClaim);
document.querySelectorAll('a[href^="#claim-"]').forEach(link => {
  link.addEventListener("click", () => {
    if (window.location.hash === link.hash) revealLinkedClaim();
  });
});
revealLinkedClaim();
"""


_REVEAL_RECORD = """
function revealLinkedRecord() {
  const hash = window.location.hash;
  if (!/^#record-[0-9]+$/.test(hash)) return;
  const record = find(hash.slice(1));
  if (!record) return;
  if (record.hidden) {
    inventorySearch.value = "";
    inventorySearch.dispatchEvent(new Event("input"));
  }
  record.closest("details").open = true;
  record.scrollIntoView();
  record.focus({preventScroll: true});
}
window.addEventListener("hashchange", revealLinkedRecord);
revealLinkedRecord();
"""
