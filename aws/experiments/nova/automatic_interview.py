"""Autonomous discovery through blind question review for one sealed connection.

Only Nova supplies interpretations and wording. The host owns the references,
validation, scheduling, and whether any follow-up can be reached.
"""
from collections import defaultdict
import re

import adaptive_interview as ai
import staged_interview as st
from portfolio_review import check, encode, safe, key, digest
from automatic_evidence import LOCAL

EXPLORE = """You have only ONE newly connected app. Investigate it for a matchmaker.
Each section has a source and action, then [id, unordered common words, independent units].
These are lossy labels, not sentences. Use domain knowledge. Find specific recurring subjects,
unusual equipment, works, hobbies, specialties, skills, related objects or planned activities.
Notice distinctive small clusters as well as the dominant theme. Distinguish a specific
discipline from a general category. Do not infer a personal role yet. A profile describes
the followed account. Photos show content only. Ignore filler, locations and incidental scenery.
Cite the first number and check its own words really support this pattern. Cite multiple
different relevant IDs when present. Never use count as ID. No personal names or identities."""
EXPLORE_END = """Return {"patterns":[["specific subject in a few words",[ids]]]}.
Up to eight distinct subjects worth investigating with one to eight relevant IDs each.
No questions yet. Omit guesses if there is no meaningful subject."""

INTERPRET = """Act as a matchmaker. Read only the new connection, including minor clues.
For each valuable pattern infer the most revealing simple possibility about the person.
What underlying skill might they have actually pursued? Prefer basic participation
before expertise or reasons. Also find specific preferences that distinguish their taste,
or the particular motive that could explain the selection of material. Consider domain
associations only if the evidence supports them. Compare a real rival explanation for each.
A purchase might be a gift, a trace of expertise might reflect spectatorship. A following
profile describes someone else. A scheduled entry is a plan. Look past app behavior,
generic categories, shopping habits and incidental photo content. Do not ask about
obvious recorded facts. If progress is recorded, investigate present engagement.
Each pattern is [id, provisional subject, independent units, action types].
Motive must be limited to one action. Use multiple distinct lines of inquiry if justified."""
INTERPRET_END = """Return {"summary":"one short sentence on the strongest patterns, without assuming personal involvement","leads":[[pattern id,"practice or experience or taste or motive","precise possible role or preference","credible rival explanation",importance]]}.
Choose ONE lowercase type per entry. Importance is an integer 3 to 5 for impact on
an introduction. Max eight leads, short phrases, no questions. Empty is fine."""

AUTHOR = """A matchmaker has a minute to understand someone. Draft simple, personal yes/no
questions. You have one app only. Leads are [id,type,plausible hypothesis,alternative,cues].
Verify one concrete thing first. For practice use Have you ever ...? followed ONLY on yes by
Do you still ...? Repeat the actual activity. For experience ask Did you ...? For taste test a
precise preference directly. For motive test one reason for that specific choice in the app.
If a denial leaves a plausible different possibility, write a separate question to verify it.
Neither branch assumes more than was answered. No speculative ambition, personal names,
identity, occupational labels, advanced specialties, filler or generic categories.
Use natural spoken English, one thought under twelve words. Standalone with you or your.
Start Have, Do, Are, Is or Did. No conjunctions, digits, slashes, commas, parentheses or quotes."""
AUTHOR_END = """Return {"ask":[[id,"opener?","continuity question only for practice or empty string","different alternative on no or empty string"]]}.
Exactly four values per row. Use "" for unused branches. Skip weak leads."""

JUDGE = """Independently review individual candidate questions for a short matchmaker interview.
Each row is [id,question,required prior answer or empty,evidence by action,independent unit count].
Ignore prior speculation. Read the actual words. Is the subject supported? Is the question
worth asking? Reject invented activities with no specific cues, vague or redundant questions,
odd English, knowledge tests, compound questions and assumptions. An association is enough to
ASK about plausible participation, never to assume it. A followed bio concerns someone else.
An invitation cannot establish attendance. An image is not proof of ownership or authorship.
Check the premise on each branch. Keep well-grounded, specific, useful questions,
including simple continuity after a matching yes. No forced minimum."""
JUDGE_END = """Return {"keep":[[id,score]]} only. Scores 5 highly revealing, 4 valuable,
3 worthwhile. Omit weak or unsupported questions. Never rewrite."""

def _list(data, field, limit):
    rows = data.get(field)
    return rows[:limit] if isinstance(rows, list) else []


def _read(p, reader, phase, rules, packet, end, tokens):
    # Retry only a malformed/incomplete reply. Transport failures propagate.
    for attempt in range(2):
        received = False
        def checked(body):
            nonlocal received
            reply = reader(body)
            received = True
            return reply
        try:
            retry = ("Return up to eight patterns. Exactly two individual ID fields, no lists of IDs. "
                     'Format {"patterns":[["specific subject", firstID, secondID]]}. '
                     "Use zero for an absent second ID.") if phase == "patterns" else (
                     end + "\nBe brief. Use valid compact JSON and half as many entries.")
            return p.read(checked, phase, rules, packet, retry if attempt else end,
                tokens if not attempt else 2*tokens)
        except (ValueError, TypeError, KeyError) as ex:
            if not received:
                raise
            p.current()
            p.audit.append(dict(phase=phase, invalid=type(ex).__name__))
    return {}


def pages(p, limit=13500):
    """Exhaustive by construction. Repeated words in an action keep all local pointers."""
    check(p.scope.mode == "source" and not p.prior)
    groups = defaultdict(list)
    for n, source, action, words, _ in st._observations(p):
        check(source in st.prep.SUPPORTED and source not in LOCAL and
              source not in st.prep.PERSONALITY_PROVIDERS and safe(action,90) and safe(words,240))
        groups[source, action, words].append(n)
    result, lookup, sections, used = [], {}, {}, 0
    for i, ((source, action, words), refs) in enumerate(sorted(groups.items()), 1):
        row = [i, words, ai._coverage(p, refs)]
        size = len(encode(row).encode()) + len(source) + len(action) + 10
        check(size <= limit)
        if used + size > limit:
            result.append((list(sections.values()), lookup))
            sections, lookup, used = {}, {}, 0
        sections.setdefault((source, action), [source, action, []])[2].append(row)
        lookup[i] = refs
        used += size
    if sections:
        result.append((list(sections.values()), lookup))
    return [(sections, lookup, digest([p.binding, sections, lookup])) for sections,lookup in result]


def discover(p, reader, page):
    sections, lookup, seal = page
    check(seal == digest([p.binding, sections, lookup]), "wrong connection page")
    check(p.scope.mode == "source" and not p.prior and not p.scope.sources & LOCAL)
    raw = _read(p, reader, "patterns", EXPLORE, dict(sections=sections), EXPLORE_END, 700)
    check(seal == digest([p.binding, sections, lookup]), "changed connection page")
    result = []
    for item in _list(raw, "patterns", 8):
        if isinstance(item, list) and len(item)==3 and all(type(i) is int for i in item[1:]):
            item = [item[0],item[1:] if item[2] else [item[1]]]
        if not isinstance(item, list) or len(item) != 2:
            continue
        label, ids = item
        if (not safe(label, 85) or not key(label) or not isinstance(ids, list) or not 1 <= len(ids) <= 8
                or any(type(i) is not int or i not in lookup for i in ids)):
            continue
        refs = sorted({n for i in ids for n in lookup[i]})
        result.append((label, refs))
    return result


def _representative(p, refs, keys, size):
    """Prevent a single unit with many variants from filling a multi-unit sample."""
    order = list(dict.fromkeys(keys[n] for n in refs))[:size]
    if size < 2 or len(order) < 2 or ai._coverage(p,refs) < 2:
        return order
    included = {p.units[n] for n in refs if keys[n] in order}
    if len(included)==1:
        order[-1] = next(keys[n] for n in refs if p.units[n] not in included)
    return order


def cues(p, refs, size=6, *, supporting=True):
    groups = defaultdict(list)
    keys = {n:tuple(p.rows[n][1:]) for n in refs}
    samples = (_representative(p,refs,keys,size) if supporting
               else list(dict.fromkeys(keys.values()))[:size])
    for src, action, words in samples:
        groups[action].append(words)
    return dict(groups)


def collect(p, reader):
    merged = {}
    for page in pages(p):
        for label, refs in discover(p, reader, page):
            merged.setdefault(key(label), [label, set()])[1].update(refs)
    return sorted(([label, sorted(refs)] for label, refs in merged.values()),
                  key=lambda t: -ai._coverage(p, t[1]))


def interpret(p, reader, motifs):
    numbered = {i:[label, refs] for i,(label, refs) in enumerate(motifs, 1)}
    material = [[i, label, ai._coverage(p, refs), sorted(set(p.rows[n][2] for n in refs))]
                for i, (label, refs) in numbered.items() if ai._warranted(p, refs)
                or any(p.rows[n][1] in st.prep.CALENDARS and p.rows[n][2] in
                       ("Scheduled entry", "Booking recorded") for n in refs)]
    available = {r[0] for r in material}
    if not material:
        return "", {}
    raw = _read(p, reader, "interpret", INTERPRET, dict(app=st._connection_name(p),
                patterns=material), INTERPRET_END, 1100)
    leads = {}
    for row in _list(raw, "leads", 8):
        if not isinstance(row, list) or len(row) != 5:
            continue
        i, kind, idea, rival, importance = row
        if (type(i) is not int or i not in available or kind not in ("practice","taste","experience","motive")
                or not safe(idea, 135) or not safe(rival, 135)
                or type(importance) is not int or not 3 <= importance <= 5):
            continue
        label, refs = numbered[i]
        if kind == "motive" and (not ai._scope(p, refs) or ai._coverage(p, refs) < 2):
            continue
        leads[len(leads)+1] = (kind, idea, rival, importance, label, refs)
    return raw["summary"] if safe(raw.get("summary"), 360) else "", leads


def _implications(kind, parent):
    if kind == "current":
        return ("Confirms this activity continues today.",
                "Keeps the past experience and rules out continuing now.")
    if kind == "attribution":
        return ("Supports this reason for the particular choice.",
                "Rules out this reason alone. Other explanations remain open.")
    if parent < 0:
        return ("Confirms the alternative separately from the first answer.",
                "Leaves the original pattern unexplained.")
    return ("Confirms this specific point. It can support a follow-up.",
            "Closes this possibility without assuming a different explanation.")


def _continuation(q, again):
    """A present question must continue the verb of the past verification."""
    past = re.match(r"^(?:have|did) you (?:ever )?([a-z]+)\b", key(q))
    now = re.match(r"^(?:do|are) you (?:still |currently )([a-z]+)\b", key(again))
    if not (past and now and st._shared_subject(q, again)):
        return False
    def root(verb):
        return re.sub(r"([a-z])\1$", r"\1", re.sub(r"(?:ing|ed|e)$", "", verb))
    a, b = key(q)[past.end():].strip(), key(again)[now.end():].strip()
    return root(past[1]) == root(now[1]) and (not (a or b) or a == b or st._shared_subject(a,b))


def write(p, reader, leads):
    if not leads:
        return []
    # Wording uses only a short excerpt. Support is checked separately.
    material = [[i, k, h, a, cues(p, refs, 3, supporting=False)] for i,(k,h,a,_,_,refs) in leads.items()]
    raw = _read(p, reader, "author", AUTHOR, dict(app=st._connection_name(p),leads=material),
                AUTHOR_END, 1270)
    cards = []
    for i, q, again, alt in ai._unambiguous(raw.get("ask"), {4}):
        if i not in leads or not ai._question(q):
            continue
        k, h, rival, weight, label, refs = leads[i]
        if not st._shared_subject(q, " ".join([label, h])):
            continue
        n = 3*i-2
        for j, question, parent in [(n,q,0),(n+1,again,n),(n+2,alt,-n)]:
            if not ai._question(question):
                continue
            if parent > 0 and (k != "practice" or not _continuation(q, question)):
                continue
            if parent < 0 and not st._shared_subject(question, " ".join([rival,label,q])):
                continue
            kind = ("current" if parent > 0 else "attribution" if k == "motive" else
                    "consolidate" if parent < 0 else "verify")
            yes, no = _implications(kind, parent)
            cards.append(dict(n=j, question=question, topic=label, parent=parent,
                              kind=kind, lane="context" if k == "motive" else "fact",
                              importance=weight, refs=refs, yes=yes, no=no))
    return cards


def review(p, reader, drafts):
    if not drafts:
        return []
    by_id = {c["n"]:c for c in drafts}
    choices = []
    for c in drafts:
        parent = c["parent"]
        prior = "" if not parent else ["yes" if parent>0 else "no", by_id[abs(parent)]["question"]]
        choices.append([c["n"], c["question"], prior, cues(p,c["refs"],4,supporting=False),
                        ai._coverage(p,c["refs"])])
    raw = _read(p, reader, "independent_review", JUDGE,
                dict(app=st._connection_name(p),candidates=choices), JUDGE_END, 650)
    scores = {n:score for n,score in ai._unambiguous(raw.get("keep"),{2})
              if n in by_id and type(score) is int and 3 <= score <= 5}
    # Reject even a model approval if the submitted sample missed every
    # distinct corroborating unit in a multi-unit proposal.
    return [dict(c, importance=scores[c["n"]]) for c in drafts if c["n"] in scores
            and cues(p,c["refs"],4) == cues(p,c["refs"],4,supporting=False)]


def generate(p, reader):
    """Supply fresh, immutable proposals to the existing connection validator."""
    p.current()
    motifs = collect(p, reader)
    summary, leads = interpret(p, reader, motifs)
    drafts = write(p, reader, leads)
    kept = review(p, reader, drafts)
    independent = alternatives(p, reader, motifs, leads)
    extra = write(p, reader, independent)
    # Assign disjoint local numbers. A second reader cannot open a branch
    # on another reader's question, even when both use the same ordinal.
    offset = 3 * len(leads)
    for card in review(p, reader, extra):
        n = card["parent"]
        kept.append(dict(card,n=card["n"]+offset,
                         parent=n+offset if n>0 else n-offset if n<0 else 0))
    raw = dict(cards=kept, summary=summary)
    connection = st.Connection(p, editorial=raw)
    counts = dict(patterns=len(motifs), leads=len(leads)+len(independent), drafts=len(drafts)+len(extra), kept=len(kept),
                  validated=len(connection.cards))
    return raw, motifs[:8], counts


def indirect(p, reader, terms):
    check(p.scope.mode == "source" and not p.prior and not p.rows and
          p.scope.sources <= st.prep.PERSONALITY_PROVIDERS)
    if not terms:
        return []
    check(isinstance(terms,(list,tuple)) and len(terms) <= 90 and
          all(safe(t,22) and re.fullmatch("[a-z]+",t) for t in terms))
    raw = _read(p, reader, "personality_hints",
                "These words recur in a prior AI reflection. Only identify tentative interests "
                "which could guide a later question backed by other evidence. Do not assert "
                "personal facts, beliefs, relationships or traits. Avoid generic abstractions.",
                dict(terms=terms), 'Return {"hints":["short subject"]} with up to five possibilities, possibly none.', 320)
    return [hint for hint in _list(raw,"hints",5) if safe(hint,72)]



PURSUE = """Take an independent second look at a new app for a matchmaker.
Do not settle for the most popular category. Which specific skill, pursuit or experience
is worth checking for personal participation? Which reason could explain repeated choices?
Rows are [id, action, recurring word, independent units, samples of other words].
ID is a reference, not a count. A word may be incidental or a fragment. Look for
a distinctive subject supported across the samples. Use domain knowledge about what
people practice, related works and affiliations. Separate a participant from an audience
member. Test the basic activity before a specialization. A plan can be for someone else.
Routine actions, everyday objects and generic sightseeing are poor evidence. A profile
is someone else's. Never assume the person pictured, taking the picture or making a
purchase owns or does what is depicted. Do not invent roles from isolated objects.
Avoid a question entirely if you have no distinctive possibility to test."""
PURSUE_END = """Return {"ideas":[[id,code,"specific possibility","different plausible explanation",importance]]}.
Integers only for id, code, importance. Code 1 = practiced a specific skill, 2 = took
part in a specific activity, 3 = one reason for a pattern of choices, 4 = distinct taste.
Use 3 to 5 for importance. Up to six distinct short possibilities. Prefer a strong
practice and a clear motive whenever supported. Do not write questions yet."""


def _recurring(p):
    check(p.scope.mode == "source" and not p.prior)
    groups = defaultdict(list)
    for n, src, action, text, unit in st._observations(p):
        check(src in st.prep.SUPPORTED and src not in LOCAL and
              src not in st.prep.PERSONALITY_PROVIDERS and safe(action,90) and safe(text,240))
        for word in sorted(set(key(text).split())):
            if len(word) >= 3:
                groups[src,action,word].append(n)
    seen, result = set(), []
    for (_, action, word), refs in sorted(groups.items(),key=lambda x:(-ai._coverage(p,x[1]),x[0])):
        if tuple(refs) in seen or ai._coverage(p, refs) < 2:
            continue
        seen.add(tuple(refs))
        labels = {n:p.rows[n][3] for n in refs}
        order = sorted(refs,key=lambda n:(-len(labels[n]),labels[n]))
        result.append((action,word,refs,_representative(p,order,labels,3)))
    return result


def alternatives(p, reader, motifs, leads):
    if len(motifs)<2 and leads:
        return {}
    groups = _recurring(p)
    if not groups:
        return {}
    packet = []
    for action, word, refs, examples in groups:
        row=[len(packet)+1,action,word,ai._coverage(p,refs),examples]
        if len(encode(packet+[row]).encode())>11800:
            break
        packet.append(row)
    if not packet:
        return {}
    raw = _read(p, reader, "pursuits", PURSUE, dict(app=st._connection_name(p),patterns=packet),
                PURSUE_END, 930)
    proposals = {}
    kinds = {1:"practice", 2:"experience", 3:"motive", 4:"taste"}
    for row in _list(raw,"ideas",6):
        if not isinstance(row,list) or len(row)!=5:
            continue
        i,code,idea,rival,weight = row
        if (type(i) is not int or not 1<=i<=len(packet) or type(code) is not int or code not in kinds
                or type(weight) is not int or not 3<=weight<=5
                or not safe(idea,95) or not safe(rival,125) or not key(idea)):
            continue
        _, word, refs, _ = groups[i-1]
        proposals[len(proposals)+1] = (kinds[code], idea, rival, weight, word, refs)
    return proposals
