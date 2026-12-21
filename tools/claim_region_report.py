"""Render already scored observations and claims offline without reinterpreting them."""
import argparse
from base64 import b64encode
from hashlib import sha256
import html
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def value(obj, key, default="—"):
    item = obj.get(key)
    return default if item is None or item == "" else str(item)


def pooled(link, field):
    return value(link, "pooled_" + field, value(link, field))


def citations(link):
    return ", ".join(link["evidence_ids"])


def heading(n, row):
    return f'{n}. {row["source"]} · {row["action"]} · {value(row, "date", "Undated")}'


def markdown(value):
    text = html.escape(str(value)).replace("\\", "\\\\")
    for char in ("`", "*", "_", "|", "[", "]", "#", "!", "~"):
        text = text.replace(char, "\\" + char)
    return " ".join(text.splitlines())


def render_markdown(report):
    output = [f'# {markdown(report["title"])}', ""]
    for text in [*report.get("summary", []), *report.get("limitations", [])]:
        output.extend([markdown(text), ""])
    if report.get("claims"):
        output.extend(["## Claims across all observations", "",
                       "| Claim and term | Term specificity | Pooled confidence | Pooled decision | Evidence IDs |",
                       "|---|---|---|---|---|"])
        for link in report["claims"]:
            cells = [f'{link["claim_id"]} · {link["claim"]} ({link["term"]})', link["specificity"],
                     pooled(link, "confidence"), pooled(link, "decision"), citations(link)]
            output.append("| " + " | ".join(map(markdown, cells)) + " |")
        output.append("")
    for n, row in enumerate(report["observations"], 1):
        output.extend([f'## {markdown(heading(n, row))}', "",
                       markdown(f'{row["id"]} · Stable ID {value(row, "stable_id", row["id"])} · Episode {value(row, "event", "unknown")}'), "",
                       markdown(value(row, "context", "No saved description.")), ""])
        if row["links"]:
            output.extend(["| Claim and term | Term specificity | This observation | All cited observations | Basis and evidence IDs |",
                           "|---|---|---|---|---|"])
            for link in row["links"]:
                cells = [f'{link["claim_id"]} · {link["claim"]} ({link["term"]})', link["specificity"],
                         f'{link["decision"]} · {link["confidence"]}',
                         f'{pooled(link, "decision")} · {pooled(link, "confidence")}',
                         f'{value(link, "reason")} · {citations(link)}']
                output.append("| " + " | ".join(map(markdown, cells)) + " |")
            output.append("")
        else:
            output.extend(["No retained claim cites this observation.", ""])
        for note in row.get("assignment", []):
            output.extend([markdown(note), ""])
        for note in row.get("audit", []):
            output.append("- " + markdown(note))
        output.append("")
    return "\n".join(output)


_STYLE = """
:root{color-scheme:light;font:16px/1.5 system-ui,sans-serif;color:#23352d;background:#f8f8f3}
body{max-width:73rem;margin:auto;padding:2rem clamp(1rem,4vw,3rem)}
h1,h2,h3,p{margin:.5em 0}h1{font:600 clamp(1.8rem,4vw,2.8rem)/1.2 Georgia,serif}
h2{font-size:1.25rem;margin-top:1.4rem}small,.muted{color:#526059}
details{background:white;border:1px solid #cbd4cc;border-radius:.5rem;padding:.7rem 1rem;margin:.5rem 0}
summary{cursor:pointer;font-weight:650}summary small{font-weight:400}
.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-size:.92rem;margin:.65rem 0}
th,td{text-align:left;vertical-align:top;padding:.45rem;border-bottom:1px solid #d9dfdb}
th{color:#365045}td{min-width:6rem;overflow-wrap:anywhere}td:first-child{min-width:13rem}
td small{display:block}code{font-size:.85em;overflow-wrap:anywhere}p{overflow-wrap:anywhere}
label{display:inline-flex;gap:.5rem;align-items:center;margin:1rem .5rem 0 0}
input{padding:.4rem;max-width:55vw;font:inherit}li{overflow-wrap:anywhere}
@media print{label,#count{display:none}details{break-inside:avoid}.scroll{overflow:visible}}
"""
_SCRIPT = """
const search = document.getElementById('search');
const rows = Array.from(document.querySelectorAll('details.observation'));
const count = document.getElementById('count');
function filter() {
  const query = search.value.trim().toLocaleLowerCase();
  let matches = 0;
  for (const row of rows) {
    row.hidden = !row.textContent.toLocaleLowerCase().includes(query);
    if (!row.hidden) matches++;
    if (query && !row.hidden) row.open = true;
  }
  count.textContent = matches + ' of ' + rows.length + ' observations';
}
search.addEventListener('input', filter);
filter();
"""


def html_table(links, show_local):
    esc = html.escape
    headers = ["Claim and term", "Term specificity"]
    if show_local:
        headers.append("This observation")
    headers += ["All cited observations", "Evidence IDs"]
    rows = []
    for link in links:
        name = esc(link["claim"])
        identity = esc(f'{link["claim_id"]} · {link["term"]}')
        cells = [f'{name}<small>{identity}</small>', esc(str(link["specificity"]))]
        if show_local:
            cells.append(f'<b>{esc(str(link["decision"]))}</b><small>{esc(str(link["confidence"]))}</small>')
        cells += [f'<b>{esc(pooled(link, "decision"))}</b><small>{esc(pooled(link, "confidence"))}</small>',
                  f'<code>{esc(citations(link))}</code>']
        rows.append("<tr>" + "".join(f"<td>{cell}</td>" for cell in cells) + "</tr>")
        if link.get("reason"):
            rows.append(f'<tr><td colspan="{len(headers)}"><small>{esc(link["reason"])}</small></td></tr>')
    return ('<div class="scroll"><table><thead><tr>' + ''.join(f'<th scope="col">{h}</th>' for h in headers)
            + '</tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')


def render_html(report):
    esc = html.escape
    digest = lambda text: b64encode(sha256(text.encode()).digest()).decode()
    policy = (f"default-src 'none'; base-uri 'none'; form-action 'none'; "
              f"style-src 'sha256-{digest(_STYLE)}'; script-src 'sha256-{digest(_SCRIPT)}'")
    title = esc(report["title"])
    body = [f'<h1>{title}</h1>']
    body.extend(f'<p>{esc(line)}</p>' for line in report.get("summary", []))
    if report.get("limitations"):
        body += ['<h2>How to read the results</h2><ul>']
        body.extend(f'<li>{esc(line)}</li>' for line in report["limitations"])
        body.append('</ul>')
    if report.get("claims"):
        body += ['<details><summary>Claims across all observations</summary>', html_table(report["claims"], False), '</details>']
    body.append('<h2>By observation</h2><label>Search <input id="search" type="search" autocomplete="off"></label>'
                '<span id="count" class="muted" role="status"></span>')
    for no, row in enumerate(report["observations"], 1):
        count = len(row["links"])
        body.append(f'<details class="observation"><summary>{esc(heading(no,row))} '
                    f'<small>· {count} {"claim" if count == 1 else "claims"}</small></summary>')
        body.append(f'<small><code>{esc(row["id"])}</code> · Stable ID <code>{esc(value(row,"stable_id",row["id"]))}</code> · Episode {esc(value(row,"event","unknown"))}</small>'
                    f'<p>{esc(value(row,"context","No saved description."))}</p>')
        body.append(html_table(row["links"], True) if count else '<p>No retained claim cites this observation.</p>')
        if row.get("assignment"):
            body.append('<h3>Local share → share with other evidence</h3>')
            body.extend(f'<p>{esc(line)}</p>' for line in row["assignment"])
        if row.get("audit"):
            body += ['<h3>Original proposals</h3><ul>']
            body.extend(f'<li>{esc(note)}</li>' for note in row["audit"])
            body.append('</ul>')
        body.append('</details>')
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" '
            f'content="{policy}"><style>{_STYLE}</style></head><body><main>'
            + ''.join(body) + f'</main><script>{_SCRIPT}</script></body></html>')


def write_reports(report, folder):
    """Write both views next to the private results, with owner-only access."""
    folder = Path(folder)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    for ext, renderer in (("html", render_html), ("md", render_markdown)):
        content = renderer(report)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as tmp:
            temp = Path(tmp.name)
            try:
                tmp.write(content)
                tmp.flush()
                os.replace(temp, folder / f"claim-regions.{ext}")
            finally:
                temp.unlink(missing_ok=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("result", type=Path)
    parser.add_argument("output_folder", type=Path)
    args = parser.parse_args()
    write_reports(json.loads(args.result.read_text(encoding="utf-8")), args.output_folder)
