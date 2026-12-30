"""Restricted prompts over public subjects. Keep the local mapping out of requests."""
from portfolio_review import check, key, digest
import automatic_interview as src
import automatic_evidence as evidence
from automatic_pipeline import Review
import staged_interview as st
import adaptive_interview as ai


_WRITE = """Design concise yes/no questions a human matchmaker could use, using ONLY the
public subject groups given. Each group is [number, subjects]. Some are fragments or mundane.
Ask about the life behind a choice. A strong opener can change how you introduce someone.
For a specific skill, the most useful first question is often Have you ever ...? Ask about
basic practice before proficiency. Then Do you still ...? about the identical activity.
For a precise taste, test whether that particular style especially appeals. For a motivation,
test one specific reason the material appeals. When there is direct course progress check
whether the person is learning now. Use real domain knowledge and plain spoken English.
A plan does not prove attendance. A bio describes other people. A photo does not show
who did what. Buying supplies may suggest a project. Never ask whether someone watched,
saved, purchased, followed, scheduled, listened to or photographed the thing. Never ask
about an app. Reject mundane activity, names, dates, places, private details, professional
identities, speculative mashups or implausible hobbies. No compound questions. No and, or,
digits or quotation marks. Optional alternative on No must remain plausible after a denial.
Ask one question for each DISTINCT pursuit. Avoid just restating the same subject."""
_END = """Return {"options":[[number,code,"opening question?","still question if Yes or empty","alternative question if No or empty"]]}.
Use 1 for actual past skill, 2 for an experience, 3 for specific preference or current learning,
4 for an explanation of a choice. Use exact subject words. Use "" for missing branches.
Choose at most six worthwhile groups. Include a practice if genuinely plausible. Empty is fine."""
_CRITIC = """Independently grade proposed matchmaker questions. Each is [number, public subjects,
opening question, if Yes, if No]. Which would reveal a meaningful, plausible, specific fact
in a brief first meeting? Keep only natural, precise questions that are grounded in a distinctive
subject. Reject distant guesses, app behavior, generic categories, shopping frequency, photo
taking, routine administration, watching or listening checks, duplicates, specialist job
assumptions and awkward phrases. A bio is about other people. A hobby question is worthwhile
when plausibly suggested even if uncertain. Score just the best opener per pursuit. A branch
must remain valid after that exact answer. A skill check can precede a matching continuity check.
Each score is 0 reject, 3 useful, 4 strong or 5 defining. Use 0 for any blank field."""
_SCORES = """Return {"scores":[[number,openingScore,yesFollowupScore,noFollowupScore]]}.
Use only integers. No minimum quota."""


def setting(p):
    return setting_for(p.scope.sources)


def setting_for(sources):
    if sources & st.prep.CALENDARS:
        return "planned events"
    if sources & evidence.MUSIC:
        return "music selections"
    if sources & st.prep.RETAIL:
        return "supplies"
    if "twitter" in sources:
        return "subjects of other profiles"
    if "photos" in sources:
        return "visual categories"
    if "duolingo" in sources:
        return "course progress"
    return "media selections"


def subjects(p, motifs, allowed):
    # Public words must occur in the screened observations themselves. A
    # discovery label alone cannot insert an instrument, experience or genre.
    groups = {}
    available = {r[0] for r in st._observations(p)}
    for label, refs in motifs:
        check(refs and all(type(n) is int and n in available for n in refs)
              and len(set(refs))==len(refs))
        public = set(key(label).split()) & allowed
        matching = sorted(n for n in refs if public.intersection(key(p.rows[n][3]).split()))
        if not matching:
            continue
        terms = sorted({w for n in matching for w in key(p.rows[n][3]).split()} & public)
        groups.setdefault(tuple(terms),set()).update(matching)
    for _, word, refs, _ in src._recurring(p):
        if word in allowed:
            groups.setdefault((word,),set()).update(refs)
    for n, _, _, text, _ in st._observations(p):
        if ai._warranted(p,[n]):
            words = tuple(sorted(allowed.intersection(key(text).split())))
            if words:
                groups.setdefault(words,set()).add(n)
    result = {}
    for words, numbers in sorted(groups.items(),key=lambda it:(-ai._coverage(p,it[1]),-len(it[0]),it[0])):
        refs = sorted(numbers)
        if ai._warranted(p,refs) or (len(words)>=2 and len(refs)==1 and p.scope.sources & st.prep.CALENDARS):
            result[len(result)+1] = (list(words),refs)
    return result


def _draft(p, reader, groups):
    rows = [[i, words] for i,(words,refs) in groups.items()]
    if not rows:
        return {}
    raw = src._read(p,reader,"public_options",_WRITE,dict(setting=setting(p),subjects=rows),_END,1140)
    drafts = {}
    for i,code,q,again,alt in ai._unambiguous(raw.get("options"),{5}):
        if i not in groups or not ai._question(q):
            continue
        words, refs = groups[i]
        if type(code) is str and code in ("1","2","3","4"):
            code=int(code)
        if type(code) is str and key(code) in words:
            code = 0  # Missing type must be resolved by the independent reviewer.
        elif type(code) is not int or code not in (1,2,3,4):
            continue
        if not st._shared_subject(q, " ".join(words)):
            continue
        if code==4 and not ai._scope(p, refs):
            continue
        if code not in (0,1) or not ai._question(again) or not src._continuation(q,again):
            again=""
        if not ai._question(alt) or not st._shared_subject(q,alt) or not ai._alternative(q,alt):
            alt=""
        drafts[i] = [code,q,again,alt]
    if not drafts:
        # A concise alternative schema handles a batch of ambiguous ordinals
        # or invalid question forms. Never repair a sentence on the host.
        raw = src._read(p,reader,"public_compact",_WRITE,dict(setting=setting(p),subjects=rows),
                'Return {"options":[[id,"Have you ever ...?","Do you still ...?"]]}. '
                'Copy unique integer IDs. Use exact subject words. For preferences use Do you '
                'with an empty follow-up. Five options maximum. No subject column. No codes.',850)
        for i,q,again in ai._unambiguous(raw.get("options"),{3}):
            if i not in groups or not ai._question(q) or not st._shared_subject(q," ".join(groups[i][0])):
                continue
            drafts[i] = [0,q,again if ai._question(again) and src._continuation(q,again) else "",""]
    return drafts


def _assess(p, reader, groups, drafts, *, select=False):
    if not drafts:
        return []
    rows = [[i,groups[i][0],*row[1:]] for i,row in drafts.items()]
    missing = any(row[0]==0 for row in drafts.values())
    end = _SCORES if not missing else (
        'Return {"scores":[[number,openingScore,yesFollowupScore,noFollowupScore,kind]]}. '
        'Five integers per row. Last integer is 1 past practice, 2 experience, '
        '3 taste or current learning, 4 reason for a choice.')
    raw = src._read(p,reader,"selection" if select else "public_scores",_SELECT if select else _CRITIC,
                    dict(setting=setting(p),options=rows),_SELECT_END if select else end,600)
    cards = []
    for i,first,second,third,*category in ai._unambiguous(raw.get("scores"),{4,5}):
        if i not in drafts or type(first) is not int or first not in (3,4,5):
            continue
        words, refs = groups[i]
        code,q,again,alt = drafts[i]
        if select and first < 4:
            continue
        if not code:
            if not category or type(category[0]) is not int or category[0] not in (1,2,3,4):
                continue
            code = category[0]
        if code==4 and not ai._scope(p,refs):
            continue
        if code!=1:
            again=""
        number = 3*i-2
        for j,(question,score,parent) in enumerate(((q,first,0),(again,second,number),(alt,third,-number))):
            if not question or type(score) is not int or score not in (3,4,5):
                continue
            kind = ("current" if parent>0 else "attribution" if code==4 else
                    "consolidate" if parent<0 else "verify")
            yes,no=src._implications(kind,parent)
            cards.append(dict(n=number+j, question=question, topic=" ".join(words), parent=parent,
                              kind=kind, lane="context" if code==4 else "fact", importance=score,
                              refs=refs, yes=yes, no=no))
    return cards


def connect(p,reader,public,*,select=False):
    check(p.scope.mode=="source" and not p.prior)
    motifs = src.collect(p, reader)
    groups = subjects(p, motifs, set(public))
    drafts = _draft(p, reader, groups)
    if select:
        cards,count=_focus(p,reader,groups,drafts)
    else:
        cards,count=_assess(p, reader, groups, drafts),len(drafts)
    raw = dict(summary="", cards=cards)
    session = st.Connection(p, editorial=raw)
    themes = [[" ".join(words),refs] for words,refs in groups.values()][:8]
    counts = dict(patterns=len(motifs),subjects=len(groups),drafts=count,
                  kept=len(cards),validated=len(session.cards))
    return Review(p,raw,themes,counts,digest([p.binding,raw,themes,counts]))


_FOCUS = """Consider independent PUBLIC subjects for a very short matchmaking interview.
Rows are [id, subject]. Earlier rows represent stronger patterns, not stronger evidence
of actually taking part. Ask one specific thing a person might really do or a specific
reason for their choices. Use specialist knowledge to identify a basic skill someone
might practice or one meaningful association behind the choice.
If relevant ask Have you ever ...? then Do you still ...? for the SAME skill. A course is
known progress so ask about learning now. For plans check real participation in the
activity itself. For visuals ask about actual involvement with the subject, not creating
images. For entertainment ask about active performance or a discriminating taste.
For profiles consider an interest, never turn the other person's work into their own.
Avoid generic enjoyment, app behavior, ordinary objects, vague projects, mere exposure,
advanced expertise or anything speculative. Use a single subject per question.
Every question must be under ten words. Never use and, or, names, digits, lists,
hyphens, commas or quotes. Use a subject word verbatim. No question quota."""
_FOCUS_END = """Choose up to five subjects. Return {"options":[[id,"question?","continuity question on yes or empty"]]}.
Three values per row. Copy the integer id of that precise subject. Omit anything weak."""
_SELECT = """You are choosing the best very few questions for a matchmaker.
Rows are [number,public subjects,question,optional continuity,optional alternative after denial].
Grade individually. Prefer verifiable real participation or a precise reason for a distinctive
choice. Prefer clear short conversational English. Omit vague enjoyment questions, generic
interest in an ordinary category, logistics, questions that just repeat the trace, a new
specific activity from a generic object, and a job based on another person's profile.
Avoid turning one subject into several adjacent verifications. A question about a concrete
skill suggested by the category is valuable even when we cannot assume involvement.
Prefer current learning over enrollment when progress is already known. If the subject
is a vague fragment with no clear human meaning, skip it. Retain at most three DIFFERENT
opening questions across this setting. No minimum. Give 5 to the most revealing question
and 4 to other worthwhile ones. Mark branches 0 unless they are relevant and coherent."""
_SELECT_END = """Return {"scores":[[number,openingScore,yesFollowupScore,noFollowupScore,kind]]}.
Five integers per row. Last integer is 1 past practice, 2 experience, 3 taste or current
learning, 4 reason for a choice. Omit rejected openings."""


def _focus(p,reader,groups,drafts):
    if not groups:
        return [],0
    rows = [[i,words] for i,(words,_) in groups.items()]
    raw = src._read(p,reader,"perspective",_FOCUS,dict(setting=setting(p),subjects=rows),_FOCUS_END,740)
    choices = {}
    pointers = {}
    for i,q,again in ai._unambiguous(raw.get("options"),{3}):
        if i not in groups or not ai._question(q) or not st._shared_subject(q," ".join(groups[i][0])):
            continue
        if not ai._question(again) or not src._continuation(q,again):
            again=""
        choices[i] = [0,q,again,""]
        pointers[i] = groups[i]
    number=len(groups)
    for i,(_,q,again,alt) in drafts.items():
        if i in choices and choices[i][1]==q:
            # Only identical subject bindings and verbatim openers can
            # share branches. Independent selection still reviews each one.
            choices[i][2] = choices[i][2] or again
            choices[i][3] = choices[i][3] or alt
            continue
        if any(key(q)==key(t[1]) for t in choices.values()):
            continue
        choices[number+i]=[0,q,again,alt]
        pointers[number+i]=groups[i]
    cards=_assess(p,reader,pointers,choices,select=True)
    return cards,len(choices)
