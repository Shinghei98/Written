"""Claim-first study entry points for an injected, approved Nova reader.

Build a separate connection session from each screened source. At the explicit
Personality boundary, re-evaluate all current observations and scoped testimony.
There is no provider, storage, profile write, or production route here.
"""
from collections import Counter, defaultdict, deque
from copy import deepcopy
import re

import automatic_evidence as evidence
import automatic_interview as automatic
from claim_graph import Graph, Session, _votes, identity
from claim_observations import inventory
from portfolio_review import Portfolio, Scope, check, digest, encode, key, safe
import prepare_internal_recall as prep
import staged_interview as st
from written_ontology.question_concepts import concept_key

UNDERSTAND = """Build a provisional portrait for a matchmaker. Do NOT write questions.
The observations are [id,source,recorded action,screened object words,number of records,
independent decision count]. Equal copies are not extra support. A measured or counted
pattern is evidence. Any claim that someone has a habit is an inference, even if the
measurements are overwhelming. Keep past participation, ongoing regular practice,
enjoyment, active following, preference and aspiration separate. Find specific subjects
the person might care about for their own sake. Look beyond ownership or exposure.
Include basic experience before any habit. Do not turn incidental words into hobbies.
Distinguish a work from its creators and doing something from appreciating it.
Use relations experience (ever), habit (regularly now), interest (now), following
(actively now), preference (now), aspiration (future). Use forms activity, work, concept,
person, group, event, character, object, organization or place. Habit requires activity.
Use the same short canonical subject and form across relations. Keep subjects concrete.
Proposals are always unverified. Never return a truth value. No minimum."""
UNDERSTAND += """
Think like a matchmaker with time for one pursuit. Which specific real-life pursuit
best explains complementary evidence? Describe the whole activity in everyday words.
Never turn tools, supplies, materials, incidental words or individual steps into
separate interests. Prefer one distinctive pursuit with several different plausible
relationships to a catalogue of nouns. Use a concise action phrase including its object.
Separate past experience from the possibility of ongoing regular practice.
The eight slots are a maximum. Two or three useful claims can be enough."""
SOURCE = """This is the first review of ONE connection. You know nothing about other apps."""
GLOBAL = """Personality is complete. Reconsider the original observations together.
Previous claims are interpretations and NEVER independent evidence. Each has a scoped
status and citations. Exact owner testimony takes priority. A context answer only changes
the interpretation of its action. A skipped item remains unknown. Indirect terms suggest
possibilities only. Look for a shared pursuit with a meaningful relationship between
independent sources, an important unresolved premise, or a new extension of something
personally confirmed. Preserve different senses of a word. No speculative pairings.
Do not ask a prior question again. Do not convert a reported interest into participation."""
CLAIMS = """Return {"claims":[[id,"relation","form","subject",importance,[observation IDs]]]}.
Choose unique positive IDs below 1000. Importance is an integer 1 to 5. Cite only the
FIRST column of observations. Use at most eight distinct proposals on this page."""

CHALLENGE = """Analyze what would have to be true for each provisional claim to follow.
Give a short evidence-based rationale, an explicit credible competing explanation, and
the uncertain assumptions that matter. No hidden deliberation. Each assumption is one
positive statement about a particular choice or group of similar choices in ONE recorded
source and action. Reuse its ID for all the claims it supports. A direct verification
of a personal fact needs no extra assumption. Do not ask a question yet. Drop a claim
that cannot be defended. Count conflicting observations separately. A dependency uses
a claim ID only when that precise answer is needed first. Never infer the opposite
explanation from a denial. A present habit needs matching past experience."""
CHALLENGE += """
An assumption is a testable statement about this person's role in an observed choice.
Use plain words under twelve words. Avoid statements about what evidence typically
implies. What would have to be true for the activity to be theirs? State that premise.
For each rationale explain the connection rather than repeating the subject label.
Reuse a premise only for claims citing ALL its observations. Keep IDs exact."""
ROUTES = """Return {"assumptions":[[id,"one short proposition",[observation IDs]]],
"inferences":[[proposal ID,"brief connection","plausible alternative",[assumption IDs],
[counterevidence observation IDs],[required signed claim IDs]]]}.
Use positive integer IDs, negative only for a required No. A required Yes uses a positive ID.
Existing claim IDs start at 1001. Use empty lists for absent fields. Assumptions must
cite a subset of the proposal's observations. No paragraphs or questions."""

ASK = """Interview a client with little time. Consider the supported and conflicting clues,
the specific rival explanation, and which claims depend on each premise. Ask the simplest
yes/no question that would settle the EXACT target. For a claim, verify only the specified
personal relationship, subject and time. For an assumption, test only its explanation of
those choices. A useful premise may settle the interpretation of several observations.
Past experience comes before continuity. A habit asks whether a person still does the SAME
activity regularly. A No ends that branch, never confirms a rival. A desire is not a habit.
Seek precise, natural wording without listing clues or mentioning apps. Never ask about a
purchase, plan or like already recorded. Avoid identity, vague questions, names and mundane
details. One short thought with you or your. No conjunctions. No artificial quota."""
ASK += """
Write direct conversational questions with a concrete verb. Avoid phrases such as
'currently have an interest' or 'had experience with'. Check experience before a habit.
Ask if an ongoing activity is still done regularly. Include a purpose or personal-use
check if this would clarify other doubtful claims. Never imply a rival from a No."""
QUESTIONS = """Return {"questions":[[target ID,"question?","what Yes clarifies","what No clarifies",
[optional signed prerequisite target IDs]]]}.
Use each supplied target ID at most once. A negative prerequisite means only after No.
A positive prerequisite means only after Yes. Do not rewrite the target. You may omit any."""
JUDGE = """Independently check candidate questions against the typed claim or scoped assumption
and its evidence. The supporting explanation may be wrong. The subject must be plausibly
suggested by those actions, including the meaning within its own domain. Reject incidental
objects, app behavior, vague topics, identity, repetition and speculative combinations.
An image or a follow cannot identify personal participation. A plan is not attendance.
Reject if a Yes would not establish EXACTLY the target, including time, frequency, role
and subject. A context question must concern only the cited action. No activation of
a prerequisite by implication. Reject a claim or branch that assumes its own conclusion.
Keep high-value first verifications and useful checks of a shared assumption."""
KEEP = """Return {"keep":[[target ID,importance]]}. Use integers 3 through 5 for
importance to an introduction. Omit poor candidates. Do not supply new wording."""

CONTEXT = """Investigate the reason behind one recorded choice, not whether an
activity is true in general. Each supplied premise affects multiple live claims.
Ask one short yes/no question that would distinguish personal use from another
explanation, or a motive for choosing this particular material. Refer specifically
to the items or material. A No only removes that interpretation of those actions.
Never ask whether the action in the record happened. Do not ask about frequency.
Reject a premise that restates a personal claim or lacks a meaningful alternative.
No conjunctions, private names or identifiers. Use you or your."""

COMBINE = """The assignment is to explain a connection between sources, not to repeat
the previous claims. Find a specific new pursuit, preference, habit or aspiration
worth checking given actual answers. Preserve verified subjects and their roles.
A new, more specific claim may have an uncertain premise about WHY someone made
a selection in one source in light of something confirmed in another. Cite both
sets of observations in that case. Never combine topics just to create a link.
Skip unrelated subjects. For an extension cite the actual confirmed claim's
observations and state its positive prerequisite in the next review."""

GLOBAL_TEST = """In this review a new hypothesis may depend on an owner answer.
Use its existing numeric claim ID (1001 or above) as a required premise. Do not
turn a known answer into a new assumption. An assumption about a connection must
describe the reason behind just ONE action. Its references must all be for that
same source and action. The personal claim may cite multiple sources. If no
action-specific premise is needed, use an empty assumption list for the claim."""


def _unique(raw, name, width):
    return st.ai._unambiguous(raw.get(name),{width})


def _ids(items, allowed, *, signed=False):
    check(isinstance(items,list) and all(type(i) is int and i and
          (abs(i) if signed else i) in allowed for i in items))
    check(len({abs(i) for i in items})==len(items))
    return items


def _subject_row(c):
    return [c["relation"],c["form"],c["subject"],c["time"]]


def _local_graph(p, measurements, weeks):
    local = inventory(p,measurements=measurements,weeks=weeks)
    refs = {r["id"]:"E"+digest([p.binding,r["id"]])[:24] for r in local["observations"]}
    # The numeric import ID is local to this source. Graph identities survive
    # a reorder of sessions at the global boundary, but not a replaced import.
    rows = {refs[r["id"]]:dict(r,id=refs[r["id"]],ordinal=r["id"],
                               unit=digest([p.binding,r["unit"]])) for r in local["observations"]}
    totals = [dict(a,id="G"+digest([p.binding,a["id"]])[:24],refs=[refs[n] for n in a["refs"]])
              for a in local["aggregates"]]
    return Graph(rows,totals)


def _packets(graph, allowed, max_bytes=13000):
    # Count every eligible decision before pagination. Names, timestamps,
    # measurements, raw descriptions and source record keys never go on the wire.
    grouped = defaultdict(list)
    for rid,r in graph.evidence.items():
        source = r["source"]
        if not r["eligible"] or source in evidence.LOCAL | prep.PERSONALITY_PROVIDERS:
            continue
        check(source in prep.SUPPORTED and safe(r["action"],90))
        words = sorted(set(key(r["object"]).split()) & allowed)
        if words:
            grouped[source,r["action"]," ".join(words)].append(rid)
    queues = defaultdict(deque)
    for group,refs in sorted(grouped.items()):
        queues[group[0]].append((group,refs))
    page, size = [], 0
    while queues:
        for name,q in list(queues.items()):
            group, refs = q.popleft()
            if not q:
                del queues[name]
            row = [len(page)+1,*group,len(refs),len(graph.units(refs))]
            cost = len(encode(row).encode())+3
            check(cost<=max_bytes, "oversize evidence group")
            if page and size+cost>max_bytes:
                yield page
                page,size=[],0
                row[0]=1
            page.append((row,refs))
            size+=cost
    if page:
        yield page


def _existing(graph, testimony, page):
    state = graph.evaluate(testimony)
    reverse = {rid:row[0] for row,refs in page for rid in refs}
    prior, ids, answers = [], {}, []
    for target,c in sorted(graph.claims.items()):
        cited = {reverse[r] for route in graph.related(target) for r in route["refs"] if r in reverse}
        if cited or any(r.get("basis") for r in graph.related(target)):
            i = 1001+len(ids)
            ids[i]=target
            prior.append([i,*_subject_row(c),state["claims"][target]["status"],sorted(cited)])
    # The graph retains testimony as its own input. The model gets a scoped
    # proposition, never a user identifier, tap token, or answer as an observation.
    seen = {}
    for t in testimony:
        target = t["target"]
        token = (target,"yes" if t["answer"]=="favourite" else t["answer"])
        refs = sorted({reverse[r] for r in t["refs"] if r in reverse})
        if not refs and t["refs"]:
            continue
        if token in seen:
            prior_answer=answers[seen[token]]
            prior_answer[2]=sorted(set(prior_answer[2]+refs))
            if t["answer"]=="favourite":
                prior_answer[1]="favourite"
            continue
        seen[token]=len(answers)
        if target in graph.premises:
            a = graph.premises[target]
            prop = ["context",a["source"],a["action"],t["question"] if graph.adaptive or t.get("exact") else a["statement"]]
        else:
            prop = ["fact",*_subject_row(graph.claims[target])]
        answers.append([prop,t["answer"],refs])
    return prior,ids,answers


def _lookup(rowids, table):
    return sorted({ref for i in _ids(rowids,table) for ref in table[i]})


def _independent(graph, refs):
    groups = defaultdict(set)
    for r in refs:
        row=graph.evidence[r]
        groups[st._modality(row["source"])].add(row["unit"])
    return any(a-b and b-a for a in groups.values() for b in groups.values())


def _relationship(graph, payload, table, known, testimony, read):
    """When ordinary synthesis only produced invalid joins, elicit a new,
    falsifiable relationship. Never guess which IDs the first call meant."""
    if not _independent(graph,[r for group in table.values() for r in group]):
        return set()
    prompt = """Find at most one meaningful relationship between two different actions.
    The original observations and scoped answers are given. What might the person
    actually do with one selection in the pursuit evidenced elsewhere? Name a NEW
    specific activity in verb form and its relation, experience, habit, interest,
    preference or aspiration. Identify a single testable assumption about the
    PURPOSE of one action. Explain how it supports the new activity and give a
    credible rival for the very same choices. Do not repeat a previous claim or
    answer. Avoid forced combinations. If none fits return an empty object."""
    end = """Return a JSON object with exactly eight keys. relation is one allowed
    relationship. activity names the specific new pursuit. choices is a list with
    ONE observation number. other is a list with ONE observation number in a DIFFERENT
    source. premise describes the specific purpose of that first choice only. logic
    explains the joint evidence. rival gives a competing explanation consistent with
    earlier answers. requires is the integer zero unless a confirmed personal answer
    is essential, in which case cite its claim ID from previous. No placeholders."""
    obj=read("relationship",prompt,payload,end,720)
    try:
        check(set(obj)=={"relation","activity","choices","other","premise","logic","rival","requires"})
        check(all(type(obj[k]) is list and len(obj[k])==1 for k in ("choices","other")))
        check(obj["relation"] in ("experience","habit","interest","preference","aspiration"))
        check(all(safe(obj[k],240) and key(obj[k]) for k in ("activity","premise","logic","rival")))
        check(len({key(obj[k]) for k in ("activity","premise","logic","rival")})==4)
        target=identity(obj["relation"],"activity",obj["activity"])
        check(target not in graph.claims)
        a,b=(_lookup(obj[k],table) for k in ("choices","other"))
        check(not set(graph.units(a+b)).intersection(graph.withdrawals(testimony)))
        check(a and b and not set(a)&set(b) and _independent(graph,a+b))
        check(len({st._modality(graph.evidence[r]["source"]) for r in b})==1)
        prior=obj["requires"]
        check(type(prior) is int)
        needs=[]
        if prior:
            check(prior in known and _votes(testimony).get(known[prior])=="yes")
            check(any(t["target"]==known[prior] and t["answer"] in ("yes","favourite")
                      and set(t["refs"])&set(a+b) for t in testimony))
            needs=[(known[prior],"yes")]
        premise=graph.assumption(obj["premise"],a)
        check(premise not in {t["target"] for t in testimony})
        graph.claim(obj["relation"],"activity",obj["activity"],4)
        graph.infer(target,a+b,obj["logic"],obj["rival"],assumptions=[premise],needs=needs)
        return {target,premise}
    except (KeyError,ValueError):
        return set()


def _investigate(graph, previous, testimony, page, read, hints, global_mode):
    rows = [row for row,_ in page]
    table = {row[0]:refs for row,refs in page}
    payload = dict(observations=rows)
    known = {}
    if global_mode:
        prior,known,answers = _existing(previous,testimony,page)
        payload.update(previous=prior,testimony=answers,indirect=hints)
    raw = read("understand", UNDERSTAND+("\n"+COMBINE if global_mode else ""), payload, CLAIMS, 980)
    drafts = {}
    for i,relation,form,subject,weight,ids in _unique(raw,"claims",6):
        try:
            check(i<1000 and type(weight) is int and 1<=weight<=5)
            refs = _lookup(ids,table)
            check(refs)
            check(not set(graph.units(refs)).intersection(graph.withdrawals(testimony)))
            target = identity(relation,form,subject)
            drafts[i] = (target,refs,[i,relation,form,subject,weight,ids])
        except ValueError:
            continue
    if not drafts:
        return set()
    raw = read("challenge",CHALLENGE+("\n"+GLOBAL_TEST if global_mode else ""),
               dict(payload,proposals=[d[2] for d in drafts.values()]),ROUTES,1760)
    assumptions = {}
    for i,phrase,ids in _unique(raw,"assumptions",3):
        try:
            refs = _lookup(ids,table)
            assumptions[i]=graph.assumption(phrase,refs)
        except ValueError:
            continue
    for target,_,proposal in drafts.values():
        if target not in graph.claims:
            graph.claim(*proposal[1:5])
    mapping = dict(known)
    mapping.update({i:d[0] for i,d in drafts.items()})
    proposals = set()
    votes = _votes(testimony)
    for i,logic,other,tests,against,requires in _unique(raw,"inferences",6):
        try:
            check(i in drafts)
            target,refs,_ = drafts[i]
            needs = [(mapping[abs(j)],"yes" if j>0 else "no") for j in _ids(requires,mapping,signed=True)]
            if global_mode:
                # A new extension needs a real, positive personal answer
                # grounded in the cited evidence. A motive alone never suffices.
                affirmed = any(v=="yes" and votes.get(k)=="yes" and
                    any(k==t["target"] and t["answer"] in ("yes","favourite")
                        and set(t["refs"]) & set(refs) for t in testimony) for k,v in needs)
                check(_independent(graph,refs) or affirmed, "global premise lacks support")
                check(target not in votes)
            test_ids = [assumptions[a] for a in _ids(tests,assumptions)]
            graph.infer(target,refs,logic,other,assumptions=test_ids,
                        against=_lookup(against,table),needs=needs)
            graph.claim(*drafts[i][2][1:5])
            proposals.add(target)
            proposals.update(test_ids)
        except (KeyError, ValueError):
            continue
    if (global_mode and not proposals and raw.get("inferences")
            and any(_independent(graph,d[1]) for d in drafts.values())):
        return _relationship(graph,payload,table,known,testimony,read)
    return proposals


def _trim(graph, protected=()):
    # Never expose an unchallenged draft as a claim. Remove recursively if a
    # dependency was discarded or formed a cycle with no independent basis.
    supported=set()
    remaining=set(graph.routes)
    while remaining:
        added={i for i in remaining if all(c in supported for c,_ in graph.routes[i]["needs"])}
        if not added:
            break
        supported.update(graph.routes[i]["claim"] for i in added)
        remaining-=added
    for i in remaining:
        del graph.routes[i]
    graph.claims = {k:c for k,c in graph.claims.items() if k in supported or k in protected}
    used = {k for r in graph.routes.values() for k in r["assumptions"]}
    graph.premises = {k:a for k,a in graph.premises.items() if k in used or k in protected}


def _facts(graph,target):
    if target in graph.premises:
        a=graph.premises[target]
        return ["assumption",a["source"],a["action"],a["statement"]]
    return ["verify",*_subject_row(graph.claims[target])]


def _examples(graph,refs,allowed):
    # Show a different decision before showing a second view of the first.
    rows,seen=[],set()
    for ref in refs:
        r = graph.evidence[ref]
        if r["unit"] in seen:
            continue
        words = sorted(set(key(r["object"]).split()) & allowed)
        if words:
            rows.append([r["source"],r["action"]," ".join(words)])
            seen.add(r["unit"])
        if len(rows)==4:
            break
    return rows


def _briefs(graph, proposed, testimony, allowed):
    state=graph.evaluate(testimony)
    offered={t["target"] for t in testimony}
    for target in sorted(proposed-offered):
        if target not in graph.claims and target not in graph.premises:
            continue
        details=[]
        for r in graph.related(target):
            if not state["inferences"][r["id"]]["active"] or r["claim"] in offered:
                continue
            c=graph.claims[r["claim"]]
            if c["form"] in ("person","group"):
                continue
            needs=[[_facts(graph,k),v,state["claims"][k]["status"]] for k,v in r["needs"]]
            details.append(dict(claim=_subject_row(c),logic=r["logic"],rival=r["alternative"],
                observations=_examples(graph,r["refs"],allowed),
                counter=_examples(graph,r["against"],allowed),requires=needs,
                assumptions=[[_facts(graph,k),state["assumptions"][k]] for k in r["assumptions"]]))
        if details:
            yield target,[_facts(graph,target),details]


def _batches(briefs,limit=12400):
    batch,size=[],0
    for target,(fact,details) in briefs:
        # Large fan-out stays intact locally even when only a sample of its
        # explanations fits the wording request.
        cost=len(encode([fact,details]).encode())+16
        while len(details)>1 and cost>limit:
            details.pop()
            cost=len(encode([fact,details]).encode())+16
        if cost>limit:
            continue
        if batch and size+cost>limit:
            yield batch
            batch,size=[],0
        batch.append((target,fact,details))
        size+=cost
    if batch:
        yield batch


def _review(graph, proposed, testimony, read, allowed, *, focus=False):
    prior={concept_key(t["question"]) for t in testimony+list(graph.cards.values())}
    corrections=[[_facts(graph,t["target"]),t["answer"]] for t in testimony
                 if t["answer"] in ("skip","no")]
    constraints=dict(do_not_repeat=corrections) if corrections else {}
    for batch in _batches(_briefs(graph,proposed,testimony,allowed)):
        ids={i:t for i,(t,_,_) in enumerate(batch,1)}
        targets=[[i,kind,detail] for i,(_,kind,detail) in enumerate(batch,1)]
        raw=read("premise_check" if focus else "anchors",CONTEXT if focus else ASK,
                 dict(targets=targets,**constraints),QUESTIONS,900 if focus else 1740)
        candidates={}
        # Nova may omit the optional final list entirely. This is the
        # documented empty default. A malformed or foreign ID stays fatal.
        for i,q,yes,no,*optional in st.ai._unambiguous(raw.get("questions"),{4,5}):
            gates=optional[0] if optional else []
            try:
                check(i in ids and st.ai._question(q) and safe(yes,200) and safe(no,200))
                check(concept_key(q) not in prior)
                prereqs=[(ids[abs(g)],"yes" if g>0 else "no") for g in _ids(gates,ids,signed=True)]
                check(ids[i] not in dict(prereqs))
                candidates[i]=(q,yes,no,prereqs)
            except ValueError:
                continue
        if not candidates:
            continue
        # No rationale or forecast from the question writer can persuade
        # the critic. It sees the exact target and the original cited clues.
        rows=[]
        for i,(q,_,_,gates) in candidates.items():
            target=ids[i]
            details=[{k:d[k] for k in ("claim","observations","counter","requires")}
                     for d in batch[i-1][2]]
            rows.append([i,_facts(graph,target),q,details,[[_facts(graph,g),v] for g,v in gates]])
        verdict=read("assess",JUDGE,dict(candidates=rows,**constraints),KEEP,650)
        for i,importance in _unique(verdict,"keep",2):
            if i not in candidates or type(importance) is not int or not 3<=importance<=5:
                continue
            q,yes,no,gates=candidates[i]
            if concept_key(q) in prior:
                continue
            try:
                graph.anchor(ids[i],q,importance,gates=gates,yes=yes,no=no)
                prior.add(concept_key(q))
            except ValueError:
                continue


def _compile(p,graph,reader,allowed,*,testimony=(),hints=()):
    p.current()
    check(not p.prior,"use source sessions for typed, scoped answers")
    check(isinstance(allowed,(set,list,tuple,frozenset)) and
          all(safe(w,40) and w==key(w) and " " not in w for w in allowed))
    allowed=frozenset(allowed)
    check(isinstance(hints,(tuple,list)) and len(hints)<=90 and all(type(t) is str and t in allowed for t in hints))
    previous=deepcopy(graph)
    global_mode=p.scope.mode=="global"

    def read(phase,instructions,packet,end,tokens):
        return automatic._read(p,reader,"claim_"+phase,(GLOBAL if global_mode else SOURCE)+"\n"+instructions,
                               packet,end,tokens)
    proposed=set()
    for page in _packets(graph,allowed):
        proposed.update(_investigate(graph,previous,testimony,page,read,list(hints),global_mode))
    _trim(graph,{t["target"] for t in testimony})
    _review(graph,proposed,list(testimony),read,allowed)
    # A general writer can exhaust its suggestions on direct verifications.
    # Give genuinely shared assumptions a separate chance, never a free pass.
    shared={a for a in proposed if a in graph.premises and
            len({r["claim"] for r in graph.related(a)})>=2}
    if shared and graph.cards and not set(graph.cards).intersection(graph.premises):
        _review(graph,shared,list(testimony),read,allowed,focus=True)
    p.current()


def connect(portfolio, reader, *, public, measurements=(), weeks=None, adaptive=False):
    """Run one connection in isolation. No past report or answers from another app."""
    graph=_local_graph(portfolio,measurements,weeks)
    graph.adaptive=adaptive
    _compile(portfolio,graph,reader,public)
    if adaptive:
        from claim_turns import AdaptiveSession
        return AdaptiveSession(portfolio,graph,reader=reader,public=public)
    return Session(portfolio,graph)


def after_personality(sessions, reader, *, public, scope, guard, personality_complete, terms=(), adaptive=False):
    """Rebuild a global portrait over the exact active collection and its answers."""
    check(isinstance(scope,Scope) and scope.mode=="global" and personality_complete is True and guard() is True)
    check(len(scope.sources & prep.PERSONALITY_PROVIDERS)==1,"exactly one current Personality required")
    sources=sorted(sessions,key=lambda s:sorted(s.portfolio.scope.sources))
    names=set()
    stamps=[]
    active=[]
    cards={}
    for s in sources:
        check(isinstance(s,Session))
        check(not getattr(s,"pending",False),"finish the outstanding source review first")
        p=s.portfolio
        check(p.scope.mode=="source" and p.scope.owner==scope.owner and not names & p.scope.sources)
        names.update(p.scope.sources)
        stamps.append(s.binding)
        active.append(s.snapshot())
        for n,c in enumerate(p.cards,1):
            rid="E"+digest([p.binding,n])[:24]
            check(rid not in cards and rid in active[-1][0].evidence)
            cards[rid]=dict(c,id=rid)
    check(names==scope.sources,"missing or stale connection")
    check(not evidence.MUSIC<=names or any(s.portfolio.scope.sources==evidence.MUSIC for s in sources))
    def still_current():
        return guard() is True and [s.binding for s in sources]==stamps
    bound=Scope(scope.owner,scope.batch,digest([scope.revision,stamps]),scope.sources)
    p=Portfolio(bound,cards,still_current)
    graph=Graph({},[],adaptive=adaptive)
    history=[]
    for source,answers in active:
        graph.evidence.update(source.evidence)
        graph.aggregates.extend(source.aggregates)
        for c in source.claims.values():
            graph.claim(c["relation"],c["form"],c["subject"],c["importance"])
        graph.premises.update(source.premises)
        graph.routes.update(source.routes)
        history.extend(answers)
    # Recompute shared decisions across imports, rather than counting a
    # summary, its source claims and their testimony as separate events.
    for n,rid in enumerate(cards,1):
        graph.evidence[rid]["unit"]=digest([bound.revision,p.units.get(n,-1)])
        if p.events.get(n) in p.cancelled_events:
            graph.evidence[rid]["eligible"]=False
    # A second calendar can withdraw an event. Neither the planned row,
    # its aggregate nor a derivative explanation should survive as support.
    active_refs={rid for rid,r in graph.evidence.items() if r["eligible"]}
    graph.aggregates=[a for a in graph.aggregates if set(a["refs"])<=active_refs]
    graph.routes={rid:r for rid,r in graph.routes.items()
                  if set(r["refs"]+r["against"])<=active_refs}
    _trim(graph)
    # Testimony remains bound to its original proposition. Even a cancelled
    # plan cannot overturn an explicit answer. Do not reuse its observations.
    for source,answers in active:
        for t in answers:
            target=t["target"]
            if target in source.claims:
                graph.claims.setdefault(target,source.claims[target])
            else:
                graph.premises.setdefault(target,source.premises[target])
    _compile(p,graph,reader,public,testimony=history,hints=terms)
    if adaptive:
        from claim_turns import AdaptiveSession
        return AdaptiveSession._after(p,graph,sources,still_current,reader=reader,public=public,hints=terms)
    return Session._after(p,graph,sources,still_current)
