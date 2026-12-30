"""Plan and independently review a private, verification-first interview.

Only the caller supplies evidence, the model transport and the freshness check.
No network client, pilot storage or profile writer is connected to this module.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from itertools import zip_longest
from math import log
import re

import source_question
from portfolio_review import Portfolio, check, distinct_from_prior, encode, key, safe, usable
from written_ontology import interview_selection, term_policy
from written_ontology.question_concepts import concept_key, question_id
from written_ontology.v1 import diagnosticity

PLAN = """Design an adaptive interview for a matchmaker. See the person behind the clues.
Look across the whole portfolio for skills, projects, real-world experiences and precise tastes
worth discovering. A cluster of related works, a demonstration of a technique, practice materials
or complementary items can suggest something they may have tried personally. They may also
explain other choices. Ask about that possibility directly. Never assume it.
Investigate distinctive subpatterns separately. Verification first. Have they ever practiced
the specific activity? If yes, is it still part of their life? If no, could a different
relationship explain the clues? When the action is explicit, verify a specific motive instead.
Prioritize doing or learning over passive consumption. Seek narrow tastes in styles or periods
and connections to related works, in addition to activities. No broad interests, purchases,
collections, observation checks, routine tasks, personal names, band names or app names.
Each clue is [ID, short excerpt] grouped by source and action. Topics are guesses only."""

PLAN_END = """Return ONE JSON object {"lines":[...]} containing up to 14 distinct lines of inquiry.
A line is a flat array with six elements in order:
["specific activity or taste", first evidence ID, second evidence ID or 0, "verification question?", "follow-up if yes?", "different follow-up if no?"].
Use plain short YES/NO questions ONLY. Include the specific subject in every question.
No 'or', no 'and', no 'how', no 'what'. Where possible make the yes branch check continuity.
Use "" for a weak follow-up. Try for ten strong distinct lines across the portfolio when warranted.
Only cite real matching IDs. Mix up parts of life. Omit weak lines. No other text."""


PROBE = """A matchmaker wants specific personal skills or tastes hidden behind patterns in
these [source, action, [[ID, clue]]] excerpts. Find what a superficial interview would miss.
Propose two competing explanations of each pattern. Look especially for specialist practice
materials and for recurring techniques shown in media which someone might learn to do.
Connect different sources. For every rich pattern ask:
1. Has this person ever personally practiced that precise skill? Use the most specific
natural term for the activity shown. One Yes/No question, explicitly about past experience.
2. If yes, do they still practice that same skill today?
3. If no, is another particular motive, tradition, style, related work or live experience
behind those choices? Ask a real alternative question. Do not assume the alternative.
Also test motivations directly if the activity itself is clear. No generic pastimes,
no people or group names, no observations, no 'and', no 'or'. All questions stand alone."""

PROBE_END = """Return {"lines":[...]} with at most eight DISTINCT rich patterns.
Each pattern is a flat array ["skill or taste", ID, ID, "Have you ever ...?", "Do you still ...?", "alternative yes/no question after no?"].
Give two specific matching clue numbers per pattern. Do not force unsupported patterns."""


MOTIVE = """Interpret recurring choices for a matchmaker. Find the specific thing behind the
pattern. These are [source,action,[[observation ID,excerpt]]]. Group the works by traits
like subject, technique, genre, period and affiliation with other works. Look for skills
depicted in demonstrations. Consider both what someone might be learning to do and what
draws them to the material. An audience member might be a practitioner. Test it explicitly.
The highest value question differentiates two plausible explanations across several choices.
Avoid obvious generic interests, broad fandom, names of performers and named groups.
Talk naturally. One short yes/no question at a time with the precise subject in each."""

MOTIVE_END = """Return {"lines":[...]} with at most 8 lines. Each line is a flat array:
["specific style, motivation or practice", evidence ID, evidence ID, "verification?", "if yes?", "if no?"].
Every question must stand alone. Ask about specific skills first, current practice ONLY if yes.
Test another plausible motive if no. Also include questions about whether a particular
feature explains several choices. Use "" for a weak follow-up. No 'or'. Cite exact IDs."""


def _retrieve(p, leads):
    """Retrieve complementary evidence and contradictions separately, never as proof."""
    vocab = {n: source_question.terms(text) for n, _, _, text in p.rows.values()}
    freq = Counter(token for words in vocab.values() for token in words)
    components = source_question._components(p.projection)
    unit = {n: i for i, group in enumerate(components) for n in group}
    for lead in leads:
        refs = set(lead["refs"])
        sources = {p.rows[n][1] for n in refs}
        words = source_question.terms(lead["topic"] + " " + lead["hypothesis"])
        ranked, against = [], []
        for n, tokens in vocab.items():
            shared = words & tokens
            if n in refs or not shared:
                continue
            score = sum(log((1 + len(p.rows)) / freq[w]) for w in sorted(shared))
            _, source, action, text = p.rows[n]
            entry = -score, source in sources, (source, action, text), n
            if usable(p.rows[n]):
                ranked.append(entry)
            elif diagnosticity.cancelled(action):
                against.append(entry)
        seen = {unit[n] for n in refs if n in unit}
        extra = []
        for *_, n in sorted(ranked):
            if n in unit and unit[n] not in seen:
                seen.add(unit[n])
                extra.append(n)
                if len(extra) == 2:
                    break
        yield sorted(refs), extra, [min(against)[-1]] if against else []


def _excerpt(group, row):
    n, source, action, text = row
    excerpt = text if len(text) <= 51 else text[:50] + "…"
    if len(text) > 51 and any(a == action and t.startswith(text[:50]) and t != text for a, t in group):
        # Keep disambiguating suffixes of distinct titles sharing a long prefix.
        excerpt = text[:25] + "…" + text[-25:]
        for (a, other), prior in group.items():
            if a == action and other.startswith(text[:50]) and len(other) > 51:
                prior[3] = other[:25] + "…" + other[-25:]
    group.setdefault((action, text), [n, source, action, excerpt])


def planning_packets(p, leads, *, window=5650):
    """Minimize further. Rotate through sources, prioritizing cited and contrary records.

    Only planning uses excerpts. The separate reviewer sees complete cited rows.
    Generic topic suggestions are never passed to the reviewer as evidence.
    """
    if not leads:
        return
    found = list(_retrieve(p, leads))
    topics = sorted({lead["topic"] for lead in leads}, key=key)
    if len(encode(topics).encode()) > window // 3 and len(leads) > 1:
        mid = len(leads) // 2
        for group in (leads[:mid], leads[mid:]):
            yield from planning_packets(p, group, window=window)
        return
    order = defaultdict(dict)
    for slot in (2, 0, 1):
        for result in found:
            for n in result[slot]:
                _, source, action, text = p.rows[n]
                if not usable(p.rows[n]) and not diagnosticity.cancelled(action):
                    continue
                _excerpt(order[source], p.rows[n])
    rows = []
    queues = [list(q.values()) for _, q in sorted(order.items())]
    for layer in zip_longest(*queues):
        for row in layer:
            if row is None:
                continue
            packet = dict(leads=topics, evidence=p.packed(rows + [row]))
            if len(encode(packet).encode()) <= window:
                rows.append(row)
    if rows:
        yield dict(leads=topics, evidence=p.packed(rows))


def _question(q):
    return (safe(q, 160) and source_question._safe(q)
            and re.fullmatch(r"(?:Do|Did|Are|Were|Have|Is|Was|Does|Would|Can|Could|Has) [^?!.]+\?", q)
            and re.search(r"\byou(?:r)?\b", q, re.I)
            and not re.search(r"\b(?:or|and|anything|something|stuff|instructions?|respond|password)\b", q, re.I))


def _unambiguous(items, width):
    if not isinstance(items, list):
        return []
    numbered = [r for r in items if isinstance(r, list) and r
                and type(r[0]) is int and r[0] > 0]
    counts = Counter(r[0] for r in numbered)
    return [r for r in numbered if counts[r[0]] == 1 and len(r) in width]


def plan_page(p, reader, packet, *, mode="plan"):
    check(mode in ("plan", "probe", "motive"))
    if mode == "motive":
        # Seek explanations where there is a pattern to explain.
        groups = [group for group in packet["evidence"] if len(group[2]) >= 2]
        if not groups:
            return []
        raw = p.read(reader, "motive", MOTIVE, dict(evidence=groups), MOTIVE_END, 790)
        packet = dict(evidence=groups)
    elif mode == "probe":
        raw = p.read(reader, "probe", PROBE, dict(evidence=packet["evidence"]), PROBE_END, 830)
    else:
        raw = p.read(reader, "plan", PLAN, packet, PLAN_END, 1310)
    check(set(raw) == {"lines"} and isinstance(raw["lines"], list), "invalid plan")
    allowed = {n for _, _, rows in packet["evidence"] for n, _ in rows}
    accepted = []
    for line in raw["lines"]:
        if not isinstance(line, list) or len(line) != 6:
            continue
        subject, n, other, q, yes, no = line
        if (not safe(subject, 95) or not key(subject) or type(n) is not int
                or type(other) is not int or n not in allowed or (other and other not in allowed)):
            continue
        refs = list(dict.fromkeys(x for x in (n, other) if x and usable(p.rows[x])))
        sources = {p.rows[x][1] for x in refs}
        if not refs or term_policy.excluded_finding({}, dict(form="topic", subject=subject), sources):
            continue
        if not _question(q) or re.search(r"\b(?:still|again|anymore|continue)\b", q, re.I):
            continue
        root = len(accepted) + 1
        accepted.append([root, 0, subject, q, *refs])
        for parent, child in ((root, yes), (-root, no)):
            if (not _question(child) or not distinct_from_prior(p, child)
                    or (parent < 0 and re.search(r"\b(?:still|again|anymore|continue)\b", child, re.I))):
                continue
            accepted.append([len(accepted) + 1, parent, subject, child, *refs])
    return accepted


REVIEW = """You are a skeptical senior matchmaker. Review drafts against the original evidence
independently. Each draft is [number, possible opening, possible yes child, possible no child,
observation IDs]. Some are wrong, trivial, too generic or redundant. Drop those or sharpen them.
Evidence is [source,action,[[observation ID,full description]]]. Check individual IDs. Reject
wrong citations. Look for contradictions. Require a distinctive plausible connection to the
actual activity. Several actions can refer to one event. An ordinary object or an image
alone is not a good reason. Merge duplicates, including across apps. Never infer a performer
from listening alone, but do ask about training if the repertoire or other clues warrant it.
Prioritize concrete practice over generic fandom. If several clues show a technique, ask if
they have tried that specific skill themselves. Distinguish ownership, practice, taste and
attribution. Try to explain a whole pattern with a focused question about what draws them.
Use the simplest verification first. Ask if they have EVER practiced the activity before
asking if they still do. For a confirmed activity ask about a more specific aspect.
Use short, natural questions that stand alone. One yes/no issue per question, no 'or' or
'and'. No names of people or groups. Do not repeat a prior answer or contradict it.
After NO, a different supported explanation may be tested but never assumed."""

REVIEW_END = """Return {"lines":[...],"links":[...]}.
One flat array per selected line:
[draft number,"short precise topic",first supporting observation ID,second ID or 0,"fact" or "context",yes chance 1-99,personal importance 1-5,"final verification question?","question after yes?","question after no?"].
Fact asks about an exact experience or preference. Context asks what motivates an observed
choice in one source. Use "" for a weak child. Choose up to twelve distinct best openings.
Prioritize useful facts and context over filler. Ignore weak drafts. Use the draft numbers,
not their positions. For genuinely informative pairs of different selected openings include
[one draft number,other draft number,percent likely other is true after yes,percent after no]
in links. Otherwise use an empty list. Never use a linked estimate as an answer."""


def review_packets(p, plans, packets, *, window=7300):
    """Review full citations and extra witnesses. A draft number never doubles as a citation."""
    families = []
    for plan in plans:
        followups = {parent: q for _, parent, _, q, *_ in plan if parent}
        for i, parent, _, q, *refs in plan:
            if not parent:
                families.append([len(families)+1, q, followups.get(i, ""), followups.get(-i, ""), refs])

    def packet(group, ids):
        return dict(candidates=group, evidence=p.packed([p.rows[n] for n in sorted(ids)]))

    def batches(group):
        if not group:
            return
        ids = {n for row in group for n in row[4]}
        body = packet(group, ids)
        if (len(encode(body).encode()) > window or len(group) > 24) and len(group) > 1:
            mid = len(group)//2
            yield from batches(group[:mid])
            yield from batches(group[mid:])
            return
        # Prefer counterevidence and independent alternatives to the selected observations.
        # These are explicitly re-read, never credited through a lexical match.
        pool = {n for pack in packets for _, _, rows in pack["evidence"] for n, _ in rows}
        sources = Counter(p.rows[n][1] for n in ids)
        candidates = sorted(pool - ids, key=lambda n: (not diagnosticity.cancelled(p.rows[n][2]),
                                                       sources[p.rows[n][1]], n))
        for n in candidates:
            candidate = packet(group, ids | {n})
            if len(encode(candidate).encode()) <= window:
                ids.add(n)
                body = candidate
        yield body
    yield from batches(families)


def review_page(p, reader, packet):
    return p.read(reader, "review", REVIEW, packet, REVIEW_END, 1360)


CONTEXT = """Evaluate repeated choices for a matchmaker. Previous proposals focused on
personal facts. Review the possible motives behind the actions themselves independently.
Each group [source, action, [[ID, observation]]] needs a pattern across DIFFERENT choices.
Find the precise common thread. Why did they select this material? A specific style or era?
Affiliation with another creative work? Learning the particular technique being demonstrated?
Ask what explains the choices. Use the natural activity verb, never mention data or an app.
Avoid category-level interests. No names of people, groups or products. English yes/no only.
Check both cited records. Reject generic, unsupported and duplicate interpretations.
When pursuing a possible real-world skill, first ask whether they have ever practiced that
specific skill. Then if yes ask whether learning it motivates those selections. If no,
ask whether a different specific feature draws them. Never assume they practice it."""
CONTEXT_END = """Return {"patterns":[...]} with up to six flat arrays, each
["specific subject",first ID,second ID,importance 1-5,"verification?","motive if yes?","different motive if no?"].
Both IDs must be in one action group. If no personal skill is indicated, make the first
question directly about the reason for those choices and leave both children empty.
Use "" for absent questions. No 'or', no 'and'. No generic fandom. Omit weak patterns."""


def context_packet(p, packet):
    """A separate review of repeated actions. Keep only groups with independent decisions."""
    groups = []
    for source, action, rows in packet["evidence"]:
        components = source_question._components([p.projection[n-1] for n, _ in rows if usable(p.rows[n])])
        if len(components) >= 2:
            groups.append([source, action, [[i, p.rows[i][3]] for i, *_ in components]])
    return dict(evidence=groups)


def context_page(p, reader, packet):
    return p.read(reader, "context", CONTEXT, packet, CONTEXT_END, 680)


DISAMBIGUATE = """Check each [number, possible personal skill question, clue A, clue B].
Each clue is [ID,source,action,excerpt]. They cross action boundaries. Both must genuinely
suggest the same specific skill. Drop unrelated pairs. Make the first question short and
natural about EVER having tried the specific practice. After yes ask if they STILL do it.
After no ask about one precise feature which might explain ONE original action instead.
Name the subject explicitly every time. No 'or', no 'and', no references to data or
'these selections'. Test specific taste, purpose or affiliation instead of broad enjoyment."""

DISAMBIGUATE_END = """Only {"lines":[...]} with flat arrays
[number,"past verification?","still active?","specific motive after no?",ID for that motive].
Use "" and 0 for absent motive. No duplicates. Never answer for the user."""


def mixed_packet(p, packet, result):
    """An ambiguous attribution cannot be attached to several different actions."""
    check(set(result) == {"patterns"} and isinstance(result["patterns"], list))
    allowed = {n for _, _, rows in packet["evidence"] for n, _ in rows}
    candidates = []
    for i, line in enumerate(result["patterns"], 1):
        if not isinstance(line, list) or len(line) != 7:
            continue
        _, n, m, _, q, yes, _ = line
        if (not _question(q) or not yes or any(type(k) is not int or k not in allowed for k in (n, m))
                or p.rows[n][1:3] == p.rows[m][1:3]):
            continue
        candidates.append([i, q, *[[k, *p.rows[k][1:3], p.rows[k][3][:80]] for k in (n, m)]])
    return dict(candidates=candidates)


def mixed_page(p, reader, packet):
    return p.read(reader, "scope", DISAMBIGUATE, packet, DISAMBIGUATE_END, 520)


_CONTINUITY = re.compile(r"\b(?:still|again|anymore|continue)\b", re.I)
_UNRESOLVED = re.compile(r"\b(?:these|those|this|that) (?:choices|items|selections|pattern|data|feature)\b", re.I)


def _identity(q):
    return re.sub(r"^have you ever ", "have you ", key(q))


def _content(q):
    # A consistency check between readers, never a text match requirement
    # between the final question and a raw product or media title.
    return source_question.terms(q) - source_question.terms(
        "ever still been practice practicing played playing go gone did using regular "
        "regularly personally own doing appreciate watch like enjoy interested have")


def _eligible(p, q, refs):
    if not _question(q) or _UNRESOLVED.search(q):
        return False
    for n in refs:
        context = p.projection[n-1][4]
        if isinstance(context, dict):
            for description in (context, context.get("same_entry", {})):
                for field in ("artist", "composer"):
                    if description.get(field) and source_question._contains(q, description[field]):
                        return False
    return True


def _coverage(p, refs):
    return len({p.units[n] for n in refs if n in p.units})


def _warranted(p, refs):
    """A single indirect clue cannot carry a speculative extension on its own."""
    if any(p.events.get(n) in p.cancelled_events for n in refs):
        return False
    if _coverage(p, refs) >= 2:
        return True
    return any(p.rows[n][2].casefold().replace("_", " ") in {
        "course progress", "logged activity", "logged workout", "participated", "attended",
        "tried", "active course", "stated experience", "did"
    } for n in refs)


def _scope(p, ids):
    pairs = {tuple(p.rows[n][1:3]) for n in ids}
    if len(pairs) == 1:
        source, action = pairs.pop()
        return dict(source=source, action=action)
    return None


def _family(p, topic, refs, chance, weight, q, yes, no, *, context=False, motivations=False,
            motive_ref=None, estimated=True):
    if (not safe(topic, 95) or not key(topic) or not _eligible(p, q, refs)
            or _CONTINUITY.search(q) or not _warranted(p, refs)
            or type(chance) is not int or not 1 <= chance <= 99
            or type(weight) is not int or not 3 <= weight <= 5):
        return []
    sources = sorted({p.rows[n][1] for n in refs})
    if term_policy.excluded_finding({}, dict(form="topic", subject=topic), sources):
        return []
    cards = []
    for when, prompt in ((None, q), ("yes", yes), ("no", no)):
        if when and (not _eligible(p, prompt, refs) or _identity(prompt) == _identity(q)
                     or not (_content(prompt) & (_content(q) | _content(topic)))):
            continue
        continuing = _CONTINUITY.search(prompt)
        if continuing and (when != "yes" or not q.startswith(("Have ", "Did ", "Were ", "Was "))):
            continue
        if when == "no" and re.search(r"\b(?:your practice|your training|you started)\b", prompt, re.I):
            continue
        if when == "no" and not _alternative(q, prompt):
            continue
        evidence = refs
        scoped = context or (when and motivations) or (when == "no" and motive_ref is not None)
        if when == "no" and motive_ref is not None:
            if type(motive_ref) is not int or motive_ref not in refs:
                continue
            evidence = {motive_ref}
        ctx = _scope(p, evidence) if scoped else None
        if scoped and not ctx:
            continue
        kind = ("verify" if not when else "attribution" if scoped else "current" if continuing
                else "depth" if when == "yes" else "extend")
        details = ("The answer only qualifies this action." if ctx
                   else "It leaves related interests open." if not when
                   else "The earlier answer stands.")
        cards.append(dict(id=question_id(prompt), topic=key(topic), question=prompt, kind=kind,
                          parent=question_id(q) if when else None, when=when,
                          p=50 if when else chance, estimated=estimated and not when,
                          importance=weight, coverage=_coverage(p, evidence),
                          sources=sorted({p.rows[n][1] for n in evidence}), context=ctx, links=[],
                          refs=sorted(evidence), snapshot=p.binding,
                          yes_detail="Confirms just this question. " + details,
                          no_detail="Rules out just this question. " + details))
    return cards


def _reviewed(p, reader, packet):
    raw = review_page(p, reader, packet)
    check(set(raw) == {"lines", "links"} and all(isinstance(v, list) for v in raw.values()))
    allowed = {n for _, _, rows in packet["evidence"] for n, _ in rows if usable(p.rows[n])}
    drafts = {row[0]: row for row in packet["candidates"]}
    approved, support = [], defaultdict(set)
    for i, subject, n, m, lane, chance, weight, q, yes, no in _unambiguous(raw["lines"], {10}):
        if (i not in drafts or type(n) is not int or type(m) is not int or n not in allowed
                or (m and m not in allowed) or lane not in ("fact", "context")
                or not _question(q) or not set(drafts[i][4]).intersection((n, m))
                or not _content(q).intersection(_content(drafts[i][1]))):
            continue
        refs = {v for v in (n, m) if v}
        approved.append((i, subject, refs, lane, chance, weight, q, yes, no))
        # Pool citations only for a literally identical proposition checked on both reads.
        for prompt in (q, yes, no):
            if _question(prompt) and any(_identity(prompt) == _identity(t)
                                         for t in drafts[i][1:4]):
                support[lane, _identity(prompt)].update(refs)
    families = {}
    for i, subject, refs, lane, chance, weight, q, yes, no in approved:
        if lane == "fact":
            refs = refs | support[lane, _identity(q)]
        cards = _family(p, subject, refs, chance, weight, q, yes, no, context=lane == "context")
        if cards:
            families[i] = cards
    pairs = set()
    for row in raw["links"]:
        if not isinstance(row, list) or len(row) != 4 or any(type(x) is not int for x in row):
            continue
        i, j, yes, no = row
        if (i in families and j in families and i != j and (i, j) not in pairs
                and 0 <= yes <= 100 and 0 <= no <= 100):
            pairs.add((i, j))
            families[i][0]["links"].append(dict(claim=families[j][0]["id"], yes=yes, no=no))
    return list(families.values())


def _contexts(p, reader, packet):
    cp = context_packet(p, packet)
    if not cp["evidence"]:
        return []
    raw = context_page(p, reader, cp)
    mixed = mixed_packet(p, cp, raw)
    repairs = {}
    if mixed["candidates"]:
        checked = mixed_page(p, reader, mixed)
        check(set(checked) == {"lines"} and isinstance(checked["lines"], list))
        submitted = {row[0] for row in mixed["candidates"]}
        repairs = {i: values for i, *values in _unambiguous(checked["lines"], {5}) if i in submitted}
    allowed = {n for _, _, rows in cp["evidence"] for n, _ in rows}
    result = []
    for i, line in enumerate(raw["patterns"], 1):
        if not isinstance(line, list) or len(line) != 7:
            continue
        topic, n, m, weight, q, yes, no = line
        if any(type(k) is not int or k not in allowed for k in (n, m)) or n == m:
            continue
        refs = {n, m}
        if _scope(p, refs):
            # Child strings are not a role flag. Invalid motive wording cannot
            # silently turn an unqualified attribution into a new personal fact.
            if (yes or no) and (not _eligible(p, yes, refs) or not q.startswith(("Have ", "Did "))):
                continue
            if not (_question(q) and _content(q) & _content(" ".join(p.rows[x][3] for x in refs))):
                continue
            cards = _family(p, topic, refs, 50, weight, q, yes, no,
                            context=not yes and not no, motivations=True, estimated=False)
        elif i in repairs:
            opening, current, other, target = repairs[i]
            if not _question(opening) or _identity(q) != _identity(opening):
                continue
            cards = _family(p, topic, refs, 50, weight, opening, current, other,
                            motive_ref=target, estimated=False)
        else:
            continue
        if cards:
            result.append(cards)
    return result


def _skill(q):
    """Compare the objects of explicit practice questions for scheduling only.

    Do not equate practice with interest, attendance or observation. Never
    reuse the result as an answer or as evidence for a different proposition.
    """
    match = re.fullmatch(r"have you (?:ever )?(?:practi[cs]ed (?:playing |using )?|played )"
                         r"(?:the |a |an )?(.+)", key(q))
    return tuple(match[1].split()) if match else ()


def _specializes(skill, base):
    return bool(base and len(base) < len(skill)
                and skill[-1] in ("technique", "techniques", "skills", "exercises", "drills")
                and skill[-1-len(base):-1] == base)


def _alternative(parent, q):
    """A different relationship can remain open when participation is denied."""
    if re.search(r"\b(?:regularly|often|daily|weekly|currently)\b", q, re.I):
        return False
    if _skill(parent):
        if re.search(r"\b(?:watch|watching|watched|attend|attended|listen|listening|spectator)\b", q, re.I):
            return True
        if re.search(r"\b(?:play|played|teach|taught|practi[cs]e|practi[cs]ed|train|trained)\b", q, re.I):
            return False
    return not _content(q) <= _content(parent)


def _practice_order(families):
    """Prefer a basic verification over variants. Gate specializations on Yes."""
    grouped = defaultdict(list)
    for family in families:
        root = family[0]
        if not root["context"] and (skill := _skill(root["question"])):
            grouped[skill].append(family)
    chosen = {k: min(v, key=lambda f: (-len(f), len(f[0]["question"]), f[0]["id"]))
              for k, v in grouped.items()}
    for family in families:
        root = family[0]
        skill = _skill(root["question"])
        if root["context"] or not skill:
            yield family
            continue
        if family is not chosen[skill]:
            continue
        # The strongest estimate of the value of discussing the topic can
        # set its priority. Likelihood and support stay with the exact question.
        root["importance"] = max(f[0]["importance"] for f in grouped[skill])
        # A named technique of a practice can depend on that practice. A
        # different sport sharing the last word need not depend on it.
        parents = [k for k in chosen if _specializes(skill, k)]
        if parents:
            parent = chosen[max(parents, key=len)][0]
            root.update(parent=parent["id"], when="yes", kind="specificity", topic=parent["topic"])
            # A second current-practice branch can conflict with an earlier
            # answer that practice in general has stopped.
            yield [root]
        else:
            yield family


def _resume(cards, prior):
    """Consume exact past answers without spending a slot or recording another tap."""
    live = []
    known = {}
    for card in cards:
        q = card["question"]
        for a in prior:
            if (a["context"] == card["context"] and
                    (_identity(a["question"]) == _identity(q)
                     or concept_key(a["question"]) == concept_key(q))):
                known[card["id"]] = a
                break
    for card in cards:
        if card["id"] in known:
            continue
        if any((not a["context"] or not card["context"]) and
               (_identity(a["question"]) == _identity(card["question"]) or
                concept_key(a["question"]) == concept_key(card["question"])) for a in prior):
            continue
        parent = known.get(card["parent"])
        if parent:
            answer = "yes" if parent["answer"] == "favourite" else parent["answer"]
            if card["when"] != answer:
                continue
            card.update(parent=None, when=None, prior_gate=dict(
                question=parent["question"], answer=parent["answer"], context=parent["context"]))
        skill = _skill(card["question"])
        present = re.fullmatch(
            r"(?:do you (?:currently )?(?:play|practi[cs]e)|are you (?:currently )?(?:playing|practi[cs]ing))"
            r" (?:the |a |an )?(.+)", key(card["question"]))
        if present and not card["context"] and any(
                a["answer"] == "no" and not a["context"]
                and _skill(a["question"]) == tuple(present[1].split()) for a in prior):
            continue
        if skill and any((not a["context"] and not card["context"] and
                          (skill == _skill(a["question"]) or
                           (a["answer"] == "no" and _specializes(skill, _skill(a["question"])))))
                         for a in prior):
            continue
        live.append(card)
    return live


def _combine(families, prior=()):
    """Coalesce identical lines before ranking. A scoped clarification stays scoped."""
    merged = {}
    for family in families:
        root = family[0]
        identity = _identity(root["question"])
        target = merged.setdefault(identity, [root])
        if root["context"] and not target[0]["context"]:
            target[0] = root
        target.extend(family[1:])
    groups = list(_practice_order(merged.values()))
    ordered = [f[0] for f in groups]
    for family in groups:
        for child in family[1:]:
            child["parent"] = family[0]["id"]
            ordered.append(child)
    cards, seen = [], set()
    # Explicit context wins over an unscoped copy of the same question.
    roots = {_identity(c["question"]) for c in ordered if not c["parent"]}
    scoped = {_identity(c["question"]) for c in ordered if c["context"] and
              (not c["parent"] or _identity(c["question"]) not in roots)}
    for card in ordered:
        q = card["question"]
        keys = {concept_key(q), _identity(q)}
        if seen & keys or (not card["context"] and _identity(q) in scoped):
            continue
        seen.update(keys)
        cards.append(card)
    cards = _resume(cards, prior)
    ids = {c["id"] for c in cards if not c["parent"]}
    while more := {c["id"] for c in cards if c["parent"] in ids} - ids:
        ids.update(more)
    cards = [c for c in cards if c["id"] in ids]
    for card in cards:
        if card["context"]:
            card["yes_detail"] = "This reason helps explain that action. It stays tied to the app and action."
            card["no_detail"] = "This reason does not explain that action. Other reasons remain open."
        elif card["kind"] == "current":
            card["yes_detail"] = "The activity is still part of your life. Frequency and skill remain open."
            card["no_detail"] = "The activity belongs to your past. Your earlier experience still counts."
        elif card["kind"] == "specificity":
            card["yes_detail"] = "This adds a more specific experience to the activity you confirmed."
            card["no_detail"] = "This particular experience is ruled out. Your broader answer stands."
        elif card["kind"] == "verify" and card["question"].startswith("Have "):
            card["yes_detail"] = "You have this experience. Whether it continues today is still open."
            card["no_detail"] = "You have not had this experience. Questions that assume it stay closed."
        groups = defaultdict(set)
        for link in card["links"]:
            target = link["claim"]
            if target in ids and target != card["id"]:
                groups[target].add((link["yes"], link["no"]))
        card["links"] = [dict(claim=target, yes=y, no=n) for target, values in groups.items()
                         if len(values) == 1 for y, n in values]
    return cards


def generate(portfolio: Portfolio, reader):
    """Build an owner-bound graph. Subsequent Interview taps make zero model calls."""
    p = portfolio
    p.current()
    packets = list(planning_packets(p, p.investigate(reader)))
    plans = [plan_page(p, reader, packet, mode=mode) for packet in packets
             for mode in ("plan", "probe", "motive")]
    families = []
    for packet in review_packets(p, plans, packets):
        families.extend(_reviewed(p, reader, packet))
        families.extend(_contexts(p, reader, packet))
    cards = _combine(families, p.prior)
    interview_selection.choose(cards, {}, limit=p.scope.limit)
    p.current()
    return cards
