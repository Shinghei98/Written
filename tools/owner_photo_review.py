"""Render the owner's offline macOS Vision review. Never feed this file to Sol."""
import argparse
from base64 import b64encode
from collections import Counter
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
import re


SCRIPT = """const q=document.querySelector('input'), kind=document.querySelector('select'),
    cards=[...document.querySelectorAll('article')], count=document.querySelector('output');
const words=cards.map(row=>row.textContent.normalize('NFKC').toLowerCase());
function filter(){
  let n=0;
  const parts=q.value.normalize('NFKC').toLowerCase().split(/\\s+/);
  cards.forEach((c,i)=>{
    const show=(!kind.value||kind.value===c.dataset.kind)&&parts.every(w=>words[i].includes(w));
    c.hidden=!show;
    if(show)n++;else c.querySelector('details')?.removeAttribute('open');
  });
  count.textContent=n.toLocaleString()+' of '+cards.length.toLocaleString();
}
q.addEventListener('input',filter);kind.addEventListener('change',filter);filter();"""

KIND = {"captured": "Camera", "saved": "Saved", "screenshot": "Screenshot"}


def render(photos, observations):
    rows, totals = [], Counter()
    lookup = {x["file"]: x for x in observations}
    if (not photos or len(lookup) != len(observations) or len(photos) != len(lookup)
            or len({p["file"] for p in photos}) != len(photos)):
        raise ValueError("Expected one result per image")
    for p in photos:
        key, kind = p["file"], p["kind"]
        if key not in lookup or not re.fullmatch("[0-9a-f]{32}[.]jpg", key) or kind not in KIND:
            raise ValueError("Unexpected photo or missing observation")
        item = lookup[key]
        totals[kind] += 1
        date = escape(str(p.get("created") or "Unknown date"))
        place = ", ".join(dict.fromkeys(escape(str(p[k])) for k in (
            "neighbourhood", "city", "region", "country") if p.get(k)))
        venue = escape(str(p.get("venue") or ""))
        if venue:
            place += (" · " if place else "") + "Nearby estimate — " + venue
        if place:
            totals["place"] += 1
        labels = " · ".join(escape(str(x).replace("_", " ")) for x in item["labels"])
        text = "\n".join(escape(str(x)) for x in item["text"])
        if text:
            totals["text"] += 1
        details = (f"<details><summary>Recognized text · {len(item['text'])} lines</summary>"
                   f"<pre>{text}</pre></details>") if text else ""
        star = " · Favorite" if p.get("favourite") is True else ""
        rows.append(f'<article data-kind="{kind}"><header>{KIND[kind]}{star} · {date} '
                    f'<small>#{key[:12]}</small></header>'
                    f'<div>{place}</div><p>{labels or "No confident visual label"}</p>{details}</article>')
    digest = b64encode(sha256(SCRIPT.encode()).digest()).decode()
    options = "".join(f'<option value="{k}">{v} ({totals[k]})</option>' for k,v in KIND.items())
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'unsafe-inline'; script-src 'sha256-{digest}'">
<meta name="robots" content="noindex,nofollow"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Written · Private photo review</title>
<style>
*{{box-sizing:border-box}}body{{margin:auto;padding:24px;max-width:920px;background:#f6f5ef;color:#19332c;font:16px/1.5 system-ui}}
h1{{font:36px Georgia;margin:10px auto}}header{{font-weight:600}}small{{font:13px monospace;color:#49635e}}
section{{background:#f6f5ef;padding:12px 0;position:sticky;top:0;display:flex;flex-wrap:wrap;gap:10px;align-items:center}}
input,select{{border:1px solid #9eb3a7;border-radius:8px;padding:10px;font:inherit;color:inherit;background:white;min-width:0}}
input{{flex:1 1 270px}}article{{border:1px solid #e1e7df;background:white;padding:16px 20px;margin:10px 0;border-radius:14px;overflow-wrap:anywhere}}
article p{{color:#4a615c;margin:6px 0}}pre{{white-space:pre-wrap;font:15px/1.5 system-ui}}summary{{cursor:pointer;color:#245946}}
</style><main><header>WRITTEN · PRIVATE · ON THIS MAC</header>
<h1>Photo evidence</h1><p>{len(rows):,} images · {totals["text"]:,} with recognized text · {totals["place"]:,} with place clues</p>
<p>Search across dates, places, visual labels and text. Labels and text are machine readings and can be wrong.
A nearby venue is an estimate. A saved image or screenshot does not establish a visit.
Multiple images can describe the same outing.</p>
<p><strong>This file contains private text.</strong> Keep it local. Apple Vision extracted these readings on this Mac. This tool sends nothing to Sol.</p>
<section><input type="search" placeholder="Search evidence" aria-label="Search evidence" autocomplete="off" spellcheck="false">
<select aria-label="Image type"><option value="">All images</option>{options}</select>
<output aria-live="polite"></output></section>{"".join(rows)}</main><script>{SCRIPT}</script></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("observations", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    html = render(json.loads(args.manifest.read_bytes())["photos"], json.loads(args.observations.read_bytes()))
    with args.output.open("x", encoding="utf-8") as output:
        output.write(html)

