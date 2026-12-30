"""Private, static views of validated consolidation, evidence and answer effects.

These renderers read only the normalized report. They do not rank proposals,
reconstruct missing questions or contact a service. The host writes both
strings with discovery_report.write_private.
"""
from base64 import b64encode
from collections import defaultdict
from hashlib import sha256
from html import escape

if __package__:
    from .discovery_report import ANSWERS, entries, incomplete_notice, index, routes, text
else:
    from discovery_report import ANSWERS, entries, incomplete_notice, index, routes, text


CONTEXT = ("Each stage uses the earlier simulated Yes answers available at that point. "
           "Status labels describe that simulation. Other choices show the effect within "
           "the current stage only. No personal claim was verified by the owner.")
GUIDE = ("Personal claims take priority. Mixed claims can reflect personal engagement "
         "alongside an obligation. Instrumental claims stay internal. Several claims "
         "can rely on one event. Confirming a group’s main claim leaves each related "
         "claim open unless the answer explicitly changes its status.")
ROUTES = ("Q marks questions on the simulated Yes path. B marks other branches. "
          "Each position shows one example route. End means the current stage ends.")
SCOPE = {"personal": "Personal", "mixed": "Mixed", "instrumental": "Instrumental"}
PARTIAL = "Partial results. Only completed stages are shown."
NO_CARD = "No question was selected for this stage."
NO_GROUP = "No consolidated claim was returned for this stage."
END = "End of stage"


def _check(ok):
    if not ok:
        raise ValueError("Invalid consolidated report")


def _choice(g):
    """Show the cited sign of personal engagement only when present in support."""
    key = g.get("choice")
    if g["scope"] == "mixed" and type(key) is int and key > 0:
        label = f"Row {key}"
        if any(line.startswith(label + " · ") for line in g["support"]):
            return label
    return ""


class Stage:
    """One shared set of navigation labels for HTML, Markdown and branch exports."""

    def __init__(self, number, stage):
        self.number, self.data = number, stage
        self.name = stage["name"]
        self.prefix = f"s{number}"
        self.groups, self.claims, self.nodes, self.effects = map(
            index, (stage["groups"], stage["claims"], stage["wire"]["nodes"], stage["effects"]))
        self.targets = defaultdict(list)
        self.members = defaultdict(list)
        for gid,g in self.groups.items():
            target = g["target"]
            _check(g["scope"] in SCOPE and type(g["events"]) is int and g["events"] >= 0)
            _check(type(target) is int and (target == 0 or target in self.claims))
            if target:
                self.targets[target].append(gid)
            for cid in g["members"]:
                _check(type(cid) is int and cid in self.claims)
                self.members[cid].append(gid)

        _check(self.effects.keys() == self.nodes.keys())
        for key, node in self.nodes.items():
            change = self.effects[key]
            _check(key > 0 and type(change["claim"]) is int and change["claim"] in self.claims)
            _check(set(node["next"]) == set(change["answers"]) == set(ANSWERS))
            for answer in ANSWERS:
                dest = node["next"][answer]
                updates = change["answers"][answer]
                _check(type(dest) is int and (dest == 0 or dest in self.nodes))
                _check(isinstance(updates,list) and all(isinstance(t,str) for t in updates))
        start = stage["wire"]["root"]
        _check(type(start) is int and (start == 0 or start in self.nodes))
        yes, paths, self.count = routes(stage["wire"], self.nodes)
        self.labels = {k:f"Q{i}" for i,k in enumerate(yes,1)}
        self.labels.update({k:f"B{i}" for i,k in enumerate((j for j in paths if j not in yes),1)})
        self.route = {k:" → ".join(["Start", *(a.title() for a in path)]) for k,path in paths.items()}
        for i,k in enumerate(yes):
            self.route[k] = "Start" + " → Yes" * i
        self.cards = defaultdict(list)
        for k in self.labels:
            self.cards[self.effects[k]["claim"]].append(k)

    def stats(self):
        d = self.data
        bits = [f'{len(self.groups):,} groups', f'{len(self.claims):,} proposals',
                f'{self.count:,} answer paths']
        if "ready_seconds" in d:
            bits.append(f'{d["ready_seconds"]:.1f} s to deck')
        if "seconds" in d:
            bits.append(f'{d["seconds"]:.1f} s full request')
        if "cost" in d:
            bits.append(f'USD {d["cost"]:.4f} estimated')
        return " · ".join(bits)

    def context(self):
        return {"health":"This review stays separate from every other stage.",
                "combined":"This review combines eligible sources and earlier simulated answers after Personality. Health stays separate."
                }.get(self.data["source"],"")

    def next_label(self,key):
        return f'{self.labels[key]} · {self.nodes[key]["question"]}' if key else END

    def claim_label(self,key):
        claim = self.claims[key]
        return f'#{key} · {claim["subject"]} ({claim["relation"]})'

    def group_info(self,g):
        target = g["target"]
        links = self.cards.get(target, [])
        cards = " / ".join(self.labels[k] for k in links) or "No playable card"
        return (f'{g["relation"]} · {g["status"]} · {g["events"]:,} distinct '
                f'{"event" if g["events"] == 1 else "events"} · {cards}')

    def link(self,kind,key,label):
        return f'<a href="#{self.prefix}{kind}{key}">{text(label)}</a>'

    def card_links(self,target):
        return " ".join(self.link("q",key,self.labels[key]) for key in self.cards.get(target,()))

    def group_html(self, g):
        gid, scope, target = g["id"], g["scope"], g["target"]
        target_link = self.link("c",target,self.claim_label(target)) if target else ""
        related = "".join(f'<li>{self.link("c",cid,self.claim_label(cid))}</li>' for cid in g["members"])
        body = _line("Sources"," · ".join(g["sources"])) + _line("Why it matters",g["why"])
        body += _line("Another explanation",g["rival"])
        body += _line("Clue for personal engagement",_choice(g))
        if target:
            body += f'<p><b>Primary claim</b> · {target_link} {self.card_links(target)}</p>'
        if related:
            body += f'<h4>Related claims</h4><ul>{related}</ul>'
        body += "<h4>Supporting evidence</h4>" + entries(g["support"])
        return f"""<details class="group" id="{self.prefix}g{gid}">
<summary><span class="pill {scope}">{SCOPE[scope]}</span> G{gid} · <bdi>{text(g["subject"])}</bdi>
<small>{text(self.group_info(g))}</small></summary><div>{body}</div></details>"""

    def anchor_html(self,key):
        node, e = self.nodes[key], self.effects[key]
        target = e["claim"]
        group_links = " ".join(self.link("g",gid,"G"+str(gid)) for gid in self.targets[target])
        claim_link = self.link("c",target,self.claim_label(target))
        lines = [f"""<article id="{self.prefix}q{key}"><div class="eyebrow">{self.labels[key]} ·
 {text(node.get("kind",""))} · {self.route[key]}</div>
<h4>{text(node["question"])}</h4>
<p>{text(node["why"])}</p><p>{group_links} {claim_link}</p><dl>"""]
        for a in ANSWERS:
            dest = node["next"][a]
            next_link = self.link("q",dest,self.next_label(dest)) if dest else END
            updates = entries(e["answers"][a]) if e["answers"][a] else "<p>No change listed.</p>"
            lines.append(f'<div><dt class="{a}">{a.title()}</dt><dd>{updates}'
                         f'<p class="next">Next → {next_link}</p></dd></div>')
        return "".join(lines) + "</dl></article>"

    def claim_html(self,c):
        cid = c["id"]
        related = dict.fromkeys(self.members[cid]+self.targets[cid])
        groups = " ".join(self.link("g",gid,"G"+str(gid)) for gid in related)
        why = _line("Interpretation",c.get("logic")) + _line("Another explanation",c.get("alternative"))
        why += _line("Review",c.get("reason"))
        if c.get("question") and cid not in self.cards:
            why += _line("Proposed question outside the deck",c["question"])
        against = "<h4>Contrary evidence</h4>" + entries(c["against"]) if c.get("against") else ""
        return f"""<details id="{self.prefix}c{cid}"><summary><bdi>{text(self.claim_label(cid))}</bdi>
<small>{text(c["status"])}</small></summary>
<div>{groups} {self.card_links(cid)}{why}<h4>Support and earlier testimony</h4>
{entries(c["support"])}{against}</div></details>"""

    def html(self):
        p = self.prefix
        groups = "".join(self.group_html(g) for g in self.groups.values()) or f"<p>{NO_GROUP}</p>"
        anchors = "".join(self.anchor_html(k) for k in self.labels) or f"<p>{NO_CARD}</p>"
        claims = "".join(self.claim_html(c) for c in self.claims.values()) or "<p>No proposals.</p>"
        parts = "".join(self.link("",key,label) for key,label in
                        (("groups","Groups"),("cards","All branches"),("claims","Evidence")))
        note = _line("Sol’s note before validation",self.data.get("note"))
        return f"""<section id="{p}"><div class="eyebrow">Stage {self.number:02d}</div>
<h2>{text(self.name)}</h2><p class="dim">{self.stats()}</p>{text(self.context())}
<div class="links">{parts}</div>{note}
<h3 id="{p}groups">Consolidated claims</h3>{groups}
<h3 id="{p}cards">All four branches</h3>{anchors}
<h3 id="{p}claims">Individual claims and evidence</h3>{claims}
<p><a href="#top">Back to stages ↑</a></p></section>"""


def _line(title,value):
    return f'<p><b>{title}</b> · {text(value)}</p>' if value else ""


def _stages(data):
    stages = [Stage(i,s) for i,s in enumerate(data["stages"],1)]
    _check(len(stages) == len({s.data["source"] for s in stages}))
    return stages


def render(data):
    stages = _stages(data)
    groups = sum(len(s.groups) for s in stages)
    claims = sum(len(s.claims) for s in stages)
    cards = sum(len(s.nodes) for s in stages)
    nav = "".join(f'<a href="#{s.prefix}">{s.number:02d}　{text(s.name)}</a>' for s in stages)
    progress = incomplete_notice(data)
    if data.get("partial") and not progress:
        progress = f'<p class="incomplete" role="note">{PARTIAL}</p>'
    css_hash = b64encode(sha256(STYLE.encode()).digest()).decode()
    content = "".join(s.html() for s in stages)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'sha256-{css_hash}'; base-uri 'none'; form-action 'none'">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="referrer" content="no-referrer"><meta name="robots" content="noindex,nofollow">
<meta name="format-detection" content="telephone=no,email=no,address=no">
<title>Written · Interview review</title><style>{STYLE}</style></head>
<body><header id="top"><div class="eyebrow">Written　 /　 Private review</div>
<h1>Claims and questions</h1>{progress}
<p>{CONTEXT}</p><p>{GUIDE}</p><p>{ROUTES}</p>
<div class="stats"><span><b>{len(stages)}</b> stages</span><span><b>{groups:,}</b> groups</span>
<span><b>{cards:,}</b> card positions</span><span><b>{claims:,}</b> proposals</span></div>
</header><div class="layout"><nav aria-label="Stages">{nav}</nav>
<main>{content}</main></div></body></html>"""


STYLE = """
:root{font:16px/1.5 system-ui,sans-serif;color:#202f30;background:#f7f7f2;
 --green:#116455;--line:#d4dfd8;--gray:#50645f;font-variant-numeric:tabular-nums}
*{box-sizing:border-box;min-width:0;scroll-margin:1rem}
body{max-width:1160px;margin:auto;padding:2rem clamp(14px,3vw,42px);overflow-wrap:anywhere}
h1,h2{font-family:Georgia,serif;font-weight:normal;line-height:1.15;letter-spacing:-.03em;margin:.35em 0}
h1{font-size:clamp(2.4rem,5vw,4.2rem)}h2{font-size:2.3rem}h3{margin:1.8rem 0 .6rem}
h4{margin:.9rem 0 .4rem}article>h4{font-size:1.25rem}
p{margin:.45rem 0}header p{max-width:78ch;color:var(--gray)}
a{color:var(--green);text-underline-offset:3px}a:hover{color:#0b433a}
a:focus-visible,summary:focus-visible,:target:not(header){outline:2px solid #b56e1a;outline-offset:3px}
.eyebrow{font-size:.78rem;text-transform:uppercase;font-weight:700;letter-spacing:.08em;color:var(--green)}
.stats,.links{display:flex;gap:.6rem 1rem;flex-wrap:wrap;align-items:center;margin:1rem 0}
.stats{border-block:1px solid var(--line);padding:.9rem 0;margin-bottom:2rem}
.stats b{font-size:1.25rem;color:var(--green)}
.links a{font-weight:600}
.layout{display:grid;grid-template-columns:200px 1fr;gap:2rem}
nav{display:grid;position:sticky;top:1rem;align-self:start;max-height:90vh;overflow:auto;padding:5px}
nav a{padding:.55rem .35rem;text-decoration:none;border-bottom:1px solid var(--line)}
nav a:hover{background:#e8ede5}
section{padding-bottom:2rem}section+section{border-top:1px solid var(--line);padding-top:2rem}
summary{padding:.72rem .9rem;cursor:pointer;font-weight:550}summary:hover{background:#f0f5f1}
summary small,.dim{color:var(--gray);font-weight:400}summary small{margin-left:.6rem}
details,article{background:white;border:1px solid var(--line);border-radius:12px;margin:.55rem 0}
details>div,article{padding:1rem}details>div{border-top:1px solid var(--line)}
.group small{display:block;margin:.3rem 0 0 1.2rem}
.pill{display:inline-block;font-size:.77rem;padding:.15rem .5rem;border-radius:8px;margin-right:.4rem}
.personal,.yes{background:#dbf1e9;color:#115e4c}.mixed,.favourite{background:#f8e9c9;color:#71530c}
.instrumental,.skip{background:#e6e9ec;color:#45505f}.no{background:#fae7e1;color:#8d4632}
.incomplete{border-left:4px solid #b56e1a;padding:.6rem 1rem;background:#fcf1d9}
.incomplete small{display:block}
dl{margin-bottom:0}dl div{display:grid;grid-template-columns:6rem 1fr;gap:.75rem;border-top:1px solid var(--line);padding:.75rem 0}
dt{font-weight:650;align-self:start;text-align:center;padding:.35rem;border-radius:8px;font-size:.89rem}
dd{margin:0}ul{padding-left:1.2rem;margin:.35rem 0}dd ul{margin-top:0}.next{font-weight:550}
@media(max-width:760px){.layout{display:block}nav{position:static;grid-template-columns:repeat(2,1fr);max-height:none;margin-bottom:2rem}}
@media(max-width:480px){dl div{display:block}dt{width:6rem;margin-bottom:.6rem}}
@media print{nav,.links{display:none}.layout{display:block}article,details{break-inside:avoid}}
"""


def _md(value):
    """Keep source text in one Markdown cell, without activating links or markup."""
    raw = escape(" ".join(str(value).split()), quote=False)
    return raw.translate({ord(ch): f"&#{ord(ch)};" for ch in "\\`*_[]|~:"})


def markdown(data):
    stages = _stages(data)
    out = ["# Claims and questions", "", "Written · Private review", ""]
    if data.get("incomplete"):
        incomplete_notice(data)  # Use the same status and numeric checks as HTML.
        item = data["incomplete"]
        out.extend([f'**{_md(item["name"])} is incomplete.** No valid deck was returned. '
                    f'Estimated cost for that request was USD {item["cost"]:.6f}.', ""])
    elif data.get("partial"):
        out.extend([f'**{PARTIAL}**', ""])
    out.extend([CONTEXT,"",GUIDE,"",ROUTES,""])

    def note(title,value):
        if value:
            out.extend([f'**{title}** · {_md(value)}',""])

    def evidence(title,rows):
        if rows:
            out.extend([f'**{title}**',"",*("- "+_md(row) for row in rows),""])

    for s in stages:
        out.extend([f'## {s.number}. {_md(s.name)}',"",s.stats(),""])
        if s.context():
            out.extend([s.context(),""])
        note("Sol’s note before validation",s.data.get("note"))
        out.extend(["### Consolidated claims",""])
        if not s.groups:
            out.extend([NO_GROUP,""])
        for gid,g in s.groups.items():
            out.extend([f'#### G{gid} · {_md(g["subject"])}',"",
                        f'**{SCOPE[g["scope"]]}** · {_md(s.group_info(g))}',""])
            note("Sources"," · ".join(g["sources"]))
            note("Why it matters",g["why"])
            note("Another explanation",g["rival"])
            note("Clue for personal engagement",_choice(g))
            if g["target"]:
                note("Primary claim",s.claim_label(g["target"]))
            evidence("Related claims",[s.claim_label(c) for c in g["members"]])
            evidence("Supporting evidence",g["support"])
        out.extend(["### All four branches",""])
        if not s.nodes:
            out.extend([NO_CARD,""])
        for key,label in s.labels.items():
            node,e = s.nodes[key],s.effects[key]
            out.extend([f'#### {label} · {_md(node["question"])}',"",s.route[key],""])
            note("Question target",s.claim_label(e["claim"]))
            note("Why ask",node["why"])
            out.extend(["| Answer | What changes | Next question |","|---|---|---|"])
            for a in ANSWERS:
                dest = s.next_label(node["next"][a])
                updates = " · ".join(map(_md,e["answers"][a])) or "No change listed."
                out.append(f'| {a.title()} | {updates} | {_md(dest)} |')
            out.append("")
        out.extend(["### Individual claims and evidence",""])
        if not s.claims:
            out.extend(["No proposals.",""])
        for cid,c in s.claims.items():
            out.extend([f'#### {_md(s.claim_label(cid))} · {_md(c["status"])}',""])
            note("Interpretation",c.get("logic"))
            note("Another explanation",c.get("alternative"))
            note("Review",c.get("reason"))
            if cid not in s.cards:
                note("Proposed question outside the deck",c.get("question"))
            evidence("Support and earlier testimony",c["support"])
            evidence("Contrary evidence",c.get("against"))
    return "\n".join(out)
