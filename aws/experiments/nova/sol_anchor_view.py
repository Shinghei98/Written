"""Offline comparison of recorded interview simulations, with no model or profile access.

The caller supplies approved display text, locally numbered codes and exact
witness descriptions. Only explicitly named fields are displayed. The order
of stages, questions and effects is the order in the supplied report.
"""
from base64 import b64encode
from hashlib import sha256
from html import escape
import re


def _check(ok):
    if not ok:
        raise ValueError("Invalid interview report")


def _text(value):
    _check(type(value) is str)
    return value


def _id(value):
    _check(_text(value).strip())
    return value


def _list(value):
    _check(type(value) is list)
    return value


def _index(rows):
    index = {}
    for row in _list(rows):
        _check(isinstance(row, dict))
        code = _id(row.get("id"))
        _check(code not in index)
        index[code] = len(index) + 1
    return index


def _refs(keys, index):
    seen = set()
    for key in _list(keys):
        _check(_id(key) in index and key not in seen)
        seen.add(key)
    return seen


def _stages(report):
    """Bind each reference within its own stage. Never equate evidence across imports."""
    _check(isinstance(report, dict))
    _text(report.get("intro"))
    _text(report.get("scenario", ""))
    stages = _list(report.get("stages"))
    for stage in stages:
        _check(isinstance(stage, dict))
        _id(stage.get("name"))
        _text(stage.get("note"))
        _check(all(type(stage.get(k)) is int for k in ("records", "visible")))
        _check(0 <= stage["visible"] <= stage["records"])
        evidence = stage.get("evidence")
        _check(isinstance(evidence, dict))
        for code, description in evidence.items():
            _id(code)
            _text(description)
        claims = _index(stage.get("claims"))
        _index(stage.get("anchors"))
        cited = set()
        for claim in stage["claims"]:
            for k in ("subject", "relation", "logic", "status"):
                _text(claim.get(k))
            cited.update(_refs(claim.get("evidence"), evidence))
        # A single observation may inform several different claims, but no
        # stage can cite more distinct records than the reader actually saw.
        _check(len(cited) <= stage["visible"])
        _check(all(evidence[code].strip() for code in cited))
        for anchor in stage["anchors"]:
            _id(anchor.get("question"))
            _id(anchor.get("kind"))
            _text(anchor.get("why"))
            _check(_id(anchor.get("target")) in claims)
            _check(anchor["target"] not in _refs(anchor.get("clarifies"), claims))
            paths = _list(anchor.get("branches"))
            answers = set()
            for path in paths:
                _check(isinstance(path, dict))
                answer = _id(path.get("answer")).strip().casefold()
                answers.add("favourite" if answer == "favorite" else answer)
                for change in _list(path.get("effects")):
                    _text(change)
                _id(path.get("next"))
                _text(path.get("why"))
            _check(not paths or (len(paths) == 4 and answers == {"yes","no","skip","favourite"}))
    return stages


_TITLE = "How answers change the interview"
_NOTICE = "Simulated answers only. No answers here have been saved to an account."
_UNPLAYED = "No answer branches were simulated for this question."
_EMPTY = "No question was offered."
_NO_CHANGE = "No claim changes were reported."


def _stats(stage):
    return (f'{stage["visible"]:,} of {stage["records"]:,} records shown to the reader'
            f' · Claims {len(stage["claims"])} · Questions {len(stage["anchors"])}')


def _queue_html(stage, prefix, claim_index):
    claims = stage["claims"]

    def link(code):
        n = claim_index[code]
        item = claims[n-1]
        return (f'<a href="#{prefix}-c{n}">{escape(code)} · {escape(item["relation"])} · '
                f'{escape(item["subject"])}</a>')

    parts = []
    for rank, anchor in enumerate(stage["anchors"], 1):
        opened = " open" if rank == 1 else ""
        parts.append(f'<details class="anchor"{opened}><summary><span class="tag">'
                     f'{rank} · {escape(anchor["kind"])} · {escape(anchor["id"])}</span>'
                     f'<span class="question">{escape(anchor["question"])}</span></summary>'
                     f'<p>{escape(anchor["why"])}</p>'
                     f'<p class="ref"><strong>Tests</strong> {link(anchor["target"])}</p>')
        if anchor["clarifies"]:
            refs = " · ".join(map(link, anchor["clarifies"]))
            parts.append(f'<p class="ref"><strong>Clarifies</strong> {refs}</p>')
        if not anchor["branches"]:
            parts.append(f'<p class="muted">{_UNPLAYED}</p>')
        else:
            parts.append('<div class="answers">')
            for branch in anchor["branches"]:
                parts.append(f'<article><h3>{escape(branch["answer"].capitalize())}</h3><ul>')
                parts.extend(f'<li>{escape(effect)}</li>' for effect in branch["effects"] or [_NO_CHANGE])
                parts.append(f'</ul><p class="next"><strong>Next</strong> {escape(branch["next"])}</p>'
                             f'<p>{escape(branch["why"])}</p></article>')
            parts.append('</div>')
        parts.append('</details>')
    return ''.join(parts) or f'<p>{_EMPTY}</p>'


def _stage_html(stage, n):
    prefix = f"stage-{n}"
    witnesses = {code: j for j, code in enumerate(stage["evidence"], 1)}
    parts = [f'<section id="{prefix}"><a class="top" href="#index">Back to index</a>'
             f'<h2>{n}. {escape(stage["name"])}</h2><p class="muted">{_stats(stage)}</p>'
             f'<p>{escape(stage["note"])}</p>',
             _queue_html(stage, prefix, _index(stage["claims"]))]
    if stage["claims"]:
        parts.append('<details class="more"><summary>Claims before this question set</summary>')
        for j, claim in enumerate(stage["claims"], 1):
            parts.append(f'<article id="{prefix}-c{j}"><span class="tag">{escape(claim["id"])} · '
                         f'{escape(claim["relation"])} · {escape(claim["status"])}</span>'
                         f'<h3>{escape(claim["subject"])}</h3><p>{escape(claim["logic"])}</p>')
            links = [f'<a href="#{prefix}-e{witnesses[k]}">{escape(k)}</a>' for k in claim["evidence"]]
            parts.append(f'<p class="ref">Evidence · {" · ".join(links) or "No record cited"}</p></article>')
        parts.append('</details>')
    if witnesses:
        parts.append(f'<details class="more"><summary>Evidence · {len(witnesses):,}</summary><dl>')
        for code, body in stage["evidence"].items():
            parts.append(f'<div id="{prefix}-e{witnesses[code]}"><dt>{escape(code)}</dt>'
                         f'<dd>{escape(body)}</dd></div>')
        parts.append('</dl></details>')
    return ''.join(parts) + '</section>'


def render(report):
    """An offline HTML document with native disclosure controls and no scripts."""
    stages = _stages(report)
    links = ''.join(f'<a href="#stage-{n}">{n}. {escape(s["name"])}</a>'
                    for n, s in enumerate(stages, 1))
    body = ''.join(_stage_html(stage,n) for n,stage in enumerate(stages, 1))
    style_hash = b64encode(sha256(_CSS.encode()).digest()).decode("ascii")
    security = ("default-src 'none'; base-uri 'none'; form-action 'none'; "
                f"style-src 'sha256-{style_hash}'")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="{security}">
<title>{_TITLE} · Written</title><style>{_CSS}</style></head>
<body><header id="index"><div class="tag">Written · Private preview</div>
<h1>{_TITLE}</h1><p><strong>{_NOTICE}</strong></p>
<p>{escape(report.get("scenario",""))}</p><p>{escape(report["intro"])}</p>
<nav aria-label="Interview stages">{links}</nav></header><main>{body}</main>
</body></html>"""


def _md(value):
    # Protect punctuation that could turn untrusted summaries into Markdown
    # links or raw HTML. Keep each supplied field on a single line.
    return re.sub(r"([\\*_\[\]~|#\x60])", r"\\\1",
                  escape(" ".join(value.splitlines()), quote=False))


def markdown(report):
    """Plain, fully expanded counterpart of the local preview."""
    stages = _stages(report)
    lines = [f"# {_TITLE}", f"**{_NOTICE}**", _md(report.get("scenario", "")), _md(report["intro"])]
    for n, stage in enumerate(stages, 1):
        lines.extend([f'## {n}. {_md(stage["name"])}', _stats(stage), _md(stage["note"])])
        if not stage["anchors"]:
            lines.append(_EMPTY)
        for rank, anchor in enumerate(stage["anchors"], 1):
            refs = " · ".join(map(_md, anchor["clarifies"]))
            lines.extend([f'### {rank}. {_md(anchor["question"])}',
                          f'{_md(anchor["id"])} · {_md(anchor["kind"])} · Tests {_md(anchor["target"])}'
                          + (f' · Clarifies {refs}' if refs else ""), _md(anchor["why"])])
            if not anchor["branches"]:
                lines.append(_UNPLAYED)
            for branch in anchor["branches"]:
                lines.extend([f'#### {_md(branch["answer"].capitalize())}',
                              "\n".join("- "+_md(item) for item in branch["effects"] or [_NO_CHANGE]),
                              f'**Next** · {_md(branch["next"])}', _md(branch["why"])])
        if stage["claims"]:
            lines.append("### Claims before this question set")
            for claim in stage["claims"]:
                refs = " · ".join(map(_md,claim["evidence"])) or "No record cited"
                lines.extend([f'**{_md(claim["id"])} · {_md(claim["subject"])}** · '
                              f'{_md(claim["relation"])} · {_md(claim["status"])}',
                              _md(claim["logic"]),f'Evidence · {refs}'])
        if stage["evidence"]:
            lines.append("### Evidence")
            lines.extend(f'**{_md(k)}** · {_md(v)}' for k,v in stage["evidence"].items())
    return "\n\n".join(line for line in lines if line)+"\n"


_CSS = """
*{box-sizing:border-box}
body{color:#1e322f;background:#f9f8f4;max-width:1050px;margin:auto;padding:3rem 5% 6rem;
  overflow-wrap:anywhere;font:16px/1.48 system-ui,sans-serif}
.tag,.muted,.ref,.top{color:#53665d;font-size:.9rem}
.tag{font-weight:650;letter-spacing:.05em}
h1,h2,.question{font:normal 2.15rem/1.16 Georgia,serif;letter-spacing:-.02em}
h1{font-size:clamp(2rem,4vw,3.3rem);margin:.4rem 0 1rem}
h2{font-size:1.65rem}h2,h3,p{margin:0 0 .5rem}h3{font-size:1rem}
a{color:#22594d;text-underline-offset:3px}
nav{display:flex;flex-wrap:wrap;gap:.55rem;margin:1.5rem 0}
nav a{font-size:.92rem;border:1px solid #cad4cc;border-radius:12px;
  padding:.48rem .78rem;text-decoration:none;background:white}
nav a:hover,summary:hover{color:#123729;background:#eff4ee}
section{border-top:1px solid #bfc9c2;padding:1.8rem 0;scroll-margin-top:.5rem}
.top{float:right}details{margin:.7rem 0}
summary{cursor:pointer;font-weight:600;color:#234c43}
:focus-visible{outline:3px solid #9f541f;outline-offset:4px}
.anchor{border-radius:16px;background:white;border:1px solid #d3dbd6;padding:1.2rem}
.question{font-size:1.46rem;display:block;margin-top:.35rem}
.anchor[open] summary{margin-bottom:1rem}
.answers{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:.65rem;margin-top:1.2rem}
article{padding:1rem;background:#f3f6f2;border-radius:12px}
article p:last-child{margin-bottom:0}.next{border-top:1px solid #cbdbcf;padding-top:.6rem}
ul{padding-left:1.1rem;margin:.6rem 0}.more{padding:.25rem .5rem}
.more article{background:white;margin:.6rem 0}
dl div{border-top:1px solid #d3dbd6;padding:.6rem;display:flex;gap:1rem}
dt{font-weight:600}dd{margin:0}
article:target,dl div:target{outline:2px solid #a35a23;background:#fff5e7}
@media(max-width:690px){body{padding:1.2rem}.answers{grid-template-columns:1fr}
 .anchor,article{padding:.9rem}.top{float:none;display:block;margin-bottom:.5rem}dl div{display:block}}
"""
