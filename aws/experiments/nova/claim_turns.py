"""Answer-conditioned Nova review. Only an accepted tap or explicit retry invokes a reader."""
from copy import deepcopy

import adaptive_interview as ai
import automatic_interview as automatic
import claim_interview as study
from claim_graph import Session, identity, _votes
from portfolio_review import check, digest, key, safe
from written_ontology.question_concepts import concept_key


RECONSIDER = """You are a matchmaker revisiting the portrait AFTER the last answer.
Start with the last question and answer. Reassess the provisional portrait. Which
explanation lost support? What remains true independently? Which NEW relationship
between this person and the subject would most improve an introduction? Seek a
fresh hypothesis even if absent from the initial claims. Give each hypothesis an
exact yes/no question. The short review must name the change from the LATEST
answer. No deliberations. Hypotheses are never confirmed by the model.

Observations are [id, source, action, screened words, record count, decision count].
Claims are [relation, form, subject, time, status]. Inferred claims are NOT evidence.
Answers give the exact proposition and answer in order. A favourite is one Yes.
A No settles ONLY the question asked. A skip settles nothing. A context answer
qualifies only those choices. Intention does not establish past or current action.
A personal fact can stand even if a record that suggested it has been disowned.
Never cite withdrawn choices as positive support or assume a rival is true.
Earlier inferences describe which logic linked clues to claims, not further facts.
The latest answer can invalidate the earlier explanation OR its rival. Neither
may be reused if contradicted. Replace a resolved contrast with a live one.
Failure to confirm one relationship never refutes another. Keep the possible
relationships separate. Do not repeat a pending question as a new idea.

For a NEW question select the most informative remaining relationship or one
important untested motive. Existing claims may deserve a new warrant. Keep the
identical short canonical subject for the same pursuit. Use relations experience
(ever), habit (regularly now), interest (enjoys now), following (actively now),
preference (now), aspiration (wants in future). Use forms activity, work, concept,
event, character, object, organization or place. A habit requires confirmed personal
experience in that exact activity. Without this confirmation do not propose
regular practice or questions that require the person to have done it.
For a habit, ask about regular practice explicitly. Do not
assume enjoyment or continued participation. Distinguish experience, present taste
and intention even for one subject. No repeats of answered or pending questions,
no synonyms of settled facts. One simple conversational yes/no question, one
relationship, concrete verb, no lists or conjunctions. Avoid generic small talk.
If no specific personal insight is warranted, return no ideas.

Cite positive support precisely. Use observation numbers from this page for records.
Support may cite affirmative answer numbers. A number in personal_support is
an independent personal fact. If that fact alone motivates a follow-up, cite it
alone with empty records. An affirmative context answer may only qualify its own
cited records, never establish personal experience. A motive question must concern the purpose
of exactly one source and action. A personal verification has empty premise.
Do not infer through a disputed premise. Each rival describes the possibility if
the client answers No. Check that both Yes and No fit every earlier answer."""
FORMAT = """Return one compact JSON object with review (one short sentence) and ideas
(a list of zero to three objects). Each idea must have these fields:
relation, form, subject, records (list of observation numbers), support (list of
affirmative answer numbers), logic (one short link from citations), rival (a different
possible explanation), premise (empty string for personal verification OR one
positive, action-specific proposition tested instead), question (tests only that
exact target), yes and no (brief precise effects). All fields except lists are strings."""
CRITIC = """An independent matchmaker is checking a new personal question.
For each candidate consider two possible clients. Both agree with the exact
testimony and recorded actions. One answers Yes, the other answers No.
What personal fact would distinguish them? Is that the exact target including
role, time and frequency? Can both clients exist? A prior personal confirmation
can independently motivate an extension on the same subject even if the
original record loses support. Past experience alone is silent on continuity
and taste. A context answer alone is silent on actual participation.
Each candidate gives number, target, wording, cited records and personal facts."""
CONTEXT = """You review a possible ambiguity about the MEANING of a choice.
The purpose has not been established. The question checks it directly. It will
not confirm any personal activity, habit, interest or aspiration. Review this as
a clarification of the records ONLY. Effects list the still uncertain claims
whose support changes on Yes and No. For each proposed context question:
1. Is the choice itself recorded and its purpose still unresolved? A statement
about personal experience alone does not answer a question about the choice.
2. Could either answer be true given the exact prior testimony?
3. Would the distinction affect the interpretation of the cited records?
4. Is the question respectful, specific, simple and limited to this action?
Reject if any check fails. Otherwise rate how much the clarification matters.
Candidate columns are number, action, question, record IDs, personal answer IDs."""
REVISIT = """Check what the newest answer CHANGES for previously reviewed questions.
For each candidate, consider two possibilities independently. Could someone give
the exact answers recorded so far, then truthfully answer Yes to this question?
Could they instead truthfully answer No? Check whether the question addresses
an uncertainty that still matters given the records and any simulated effects
on the remaining claims. Do not count an inference as a fact. A personal question
addresses one relationship. A context question concerns the reason for the cited
choice. Report whether both branches remain live, the transcript settles one
already, or the inquiry has lost its relevance. Candidate columns are number,
target, exact question, cited records, supporting personal answer numbers."""
LIVE = """Return {"checks":[[candidate number,"one short reason","status"]]}.
For every candidate choose one status from open, settled, irrelevant, contradictory.
Only open means both possible and still useful. No additional text."""
SCORE = """Return {"scores":[[candidate number,"Yes would establish","No would establish","status"]]}.
Review every candidate once. State both outcomes as short sentences. Use status
open when both clients are possible, their difference matches the target and
the cited records or personal facts make this a meaningful subject. Otherwise
specify settled, contradictory, mismatched, unsupported or irrelevant. No extra text."""
GLOBAL = """Personality is complete. Consider all active connections and their answers.
Require independent modalities or a relevant confirmed personal answer for new
extensions. Indirect hints are never evidence. Avoid manufactured connections."""
SOURCE = """Use this connection and its answers alone. Other sources are unknown."""
REVISE = """A mechanical check blocked the previous attempt. Try ONE new
direct personal verification. What is still worth learning for an introduction?
Use the relationships that remain possible given the exact answers. Asking
about enjoyment of doing an activity requires that the client has tried it.
Wanting to do something, doing it, and enjoying it are separate propositions.
If a client denies a relationship, choose a different relationship. A No about
one motive leaves independent personal answers intact. A confirmed motive
qualifies the cited records only. Set premise to the empty string. Never
put a question, answer or explanation in premise. Use empty records and cite
the personal support number when the only support is an affirmative personal
answer. Do not repeat any attempted question. Abstain if no useful alternative."""


def _packet(graph, history, page, hints):
    state = graph.evaluate(history)
    votes = _votes(history)
    table = {row[0]:refs for row,refs in page}
    index = {r:n for n,refs in table.items() for r in refs}

    def ids(refs):
        return sorted({index[r] for r in refs if r in index})

    support, answers, withdrawn = {}, [], set()
    for i,t in enumerate(history,1):
        target=t["target"]
        direct=target in graph.claims
        if direct and votes.get(target)=="yes" and t["answer"] in ("yes","favourite"):
            if target not in support.values():
                support[i]=target
        if not direct and votes.get(target) in ("no","contested"):
            withdrawn.update(graph.units(graph.premises[target]["refs"]))
        answers.append(dict(number=i, kind="personal" if direct else "context",
                            question=t["question"], answer=t["answer"], records=ids(t["refs"]),
                            target=study._subject_row(graph.claims[target]) if direct else
                            [graph.premises[target]["source"],graph.premises[target]["action"]]))
    blocked=[n for n,refs in table.items() if withdrawn.intersection(graph.units(refs))]
    claims=[]
    inferences=[]
    for c,v in sorted(graph.claims.items()):
        if c in votes or any(ids(r["refs"]) or r.get("basis") for r in graph.related(c)):
            claims.append([*study._subject_row(v),state["claims"][c]["status"]])
            for r in graph.related(c):
                if c in votes or not (ids(r["refs"]) or r.get("basis")):
                    continue
                inferences.append(dict(target=study._subject_row(v),records=ids(r["refs"]),
                    active=state["inferences"][r["id"]]["active"],logic=r["logic"],
                    rival=r["alternative"],counter=ids(r["against"]),
                    requires=[[*study._subject_row(graph.claims[t]),vote] for t,vote in r["needs"]],
                    context=[[graph.premises[a]["statement"],state["assumptions"][a]]
                             for a in r["assumptions"] if a not in votes]))
    pending, effects={}, {}
    for option in graph.options(history):
        target=option["id"]
        routes=[r for r in graph.related(target) if r["id"] in state["claims"][r["claim"]]["active"]
                and not state["inferences"][r["id"]]["awaiting"]
                and not withdrawn.intersection(graph.units(r["refs"]))]
        if not routes:
            continue
        base={b for r in routes for b in r.get("basis",())}
        records=ids([ref for r in routes for ref in r["refs"]])
        fact=study._facts(graph,target)
        if target in graph.premises:
            records=ids(graph.premises[target]["refs"])
            fact=fact[:3]
        if not records and (not base or target in graph.premises):
            continue
        pending[target]=[fact,option["question"],records,[n for n,c in support.items() if c in base]]
        effects[target]=[[*study._subject_row(graph.claims[v["claim"]]),v["yes"],v["no"]]
                         for v in option["links"] if v["yes"]!=v["no"]]
    payload=dict(observations=[r for r,_ in page],claims=claims,answers=answers,
                 withdrawn=blocked,personal_support=list(support),indirect=list(hints))
    return payload,table,support,pending,effects,inferences


def _structured(raw):
    fields=set("relation form subject records support logic rival premise question yes no".split())
    return (type(raw) is dict and set(raw)==fields and
            all(type(raw[k]) is (list if k in {"records","support"} else str) for k in fields))


def _idea(graph, history, raw, table, support, global_mode):
    check(_structured(raw))
    check(all(safe(raw[k],240) and key(raw[k]) for k in ("logic","rival","yes","no")))
    check(type(raw["premise"]) is str)
    refs=study._lookup(raw["records"],table)
    votes=_votes(history)
    qualifiers={i:t["target"] for i,t in enumerate(history,1)
                if t["target"] in graph.premises and votes.get(t["target"])=="yes"
                and t["answer"] in ("yes","favourite")}
    citations=study._ids(raw["support"],support.keys()|qualifiers.keys())
    basis=[support[i] for i in citations if i in support]
    contexts=[qualifiers[i] for i in citations if i in qualifiers]
    check(all(set(graph.premises[t]["refs"])<=set(refs) for t in contexts),
          "a context answer qualifies only its own records")
    check(refs or basis,"missing positive support")
    check(not set(graph.units(refs)).intersection(graph.withdrawals(history)),
          "withdrawn records cannot support this question")
    if global_mode:
        check(study._independent(graph,refs) or basis,"unsupported global extension")
    relation,form,subject=(raw[k] for k in ("relation","form","subject"))
    claim=identity(relation,form,subject)
    seen={t["target"] for t in history}
    check(claim not in seen,"already addressed")
    check(ai._question(raw["question"]))
    # A denied activity cannot support a verification of enjoyment doing it.
    # Interest in related material and future intent are distinct propositions.
    if form=="activity" and relation in ("interest","preference") and not raw["premise"]:
        check(votes.get(identity("experience",form,subject)) not in ("no","contested"),
              "experiential taste presumes denied participation")
    old_card=graph.cards.get(claim)
    independent=(old_card and not old_card.get("retired") and not old_card["gates"] and basis
                 and not refs and not raw["premise"] and not graph.evaluate(history)["claims"][claim]["active"])
    check(concept_key(raw["question"]) not in
          {concept_key(c["question"]) for k,c in graph.cards.items() if not (independent and k==claim)},
          "duplicate question")
    if relation=="habit":
        past=identity("experience",form,subject)
        check(past in support.values(),"unverified experience")
        if past not in basis:
            basis.append(past)
    # Never override a gate on a waiting card with a new wording.
    if old_card and not independent:
        check(raw["premise"] and claim in graph.ready(history,graph.evaluate(history)))
    if claim in graph.claims and not basis:
        old=graph.evaluate(history)
        prior=graph.related(claim)
        if prior and all(not old["inferences"][r["id"]]["active"] or
                         old["inferences"][r["id"]]["awaiting"] for r in prior):
            used={u for r in prior for u in graph.units(r["refs"])}
            check(set(graph.units(refs))-used,"same evidence behind a prerequisite")
    graph.claim(relation,form,subject,3)
    target=claim
    if raw["premise"]:
        check("?" not in raw["premise"] and key(raw["premise"])!=key(raw["question"])
              and key(raw["premise"]) not in
              {key(t["question"]) for t in history},"expected a new declarative premise")
        target=graph.assumption(raw["premise"],refs)
        check(target not in seen and target not in graph.cards)
        contexts.append(target)
    # Preserve applicable context qualifications on the cited decisions.
    # New testimony-only explanations can survive the loss of those decisions.
    units=set(graph.units(refs))
    for a,item in graph.premises.items():
        if not units.intersection(graph.units(item["refs"])):
            continue
        check(votes.get(a) not in ("no","contested"))
        if set(item["refs"])<=set(refs) and any(r["claim"]==claim for r in graph.related(a)):
            contexts.append(a)
    graph.infer(claim,refs,raw["logic"],raw["rival"],assumptions=contexts,
                needs=[(k,"yes") for k in basis],basis=basis)
    graph.anchor(target,raw["question"],3,yes=raw["yes"],no=raw["no"])
    check(target in graph.ready(history,graph.evaluate(history)))
    return target,[study._facts(graph,target),raw["question"],raw["records"],
                   [n for n,c in support.items() if c in basis]]


def _assess(read, data, candidates, effects):
    # Existing questions already passed independent wording review. Test
    # their continued relevance against the answer. Evaluate new ones afresh.
    for kind,rules in (("pending",REVISIT),("assumption",CONTEXT),("verify",CRITIC)):
        group=[c for c in candidates if ("pending" if c[2] is None else c[1][0][0])==kind]
        if not group:
            continue
        choices=[[i,*entry] for i,(_,entry,_,_) in enumerate(group,1)]
        changes=[[i,effects[t]] for i,(t,_,_,_) in enumerate(group,1) if effects.get(t)]
        pending=kind=="pending"
        outcome="checks" if pending else "scores"
        allowed={"open","settled","irrelevant","contradictory"}
        if not pending:
            allowed.update(("unsupported","mismatched"))
        result=read("assess_"+kind,rules,dict(data,candidates=choices,effects=changes),LIVE if pending else SCORE,850)
        scores=study._unique(result,outcome,3 if pending else 4)
        check(len(scores)==len(group)==len(result.get(outcome,[])) and
              all(all(safe(d,200) and key(d) for d in detail) and type(v) is str and v in allowed and 1<=i<=len(group)
                  for i,*detail,v in scores),
              "incomplete question review")
        for i,*detail,verdict in scores:
            check(pending or verdict!="open" or key(detail[0])!=key(detail[1]),"identical outcomes")
            yield detail,verdict,group[i-1]


def _propose(graph, history, draft, log, table, support, global_mode, *, failed=()):
    review=draft.get("review")
    ideas=draft.get("ideas")
    check(isinstance(ideas,list) and len(ideas)<=(1 if failed else 3) and safe(review,400) and key(review)
          and all(_structured(r) for r in ideas),"incomplete reassessment")
    log["review"]=review
    for raw in ideas:
        if not all(safe(raw[k],240) for k in ("question","logic","rival")):
            continue
        note=dict(question=raw["question"],logic=raw["logic"],alternative=raw["rival"],accepted=False)
        previous={concept_key(q) for q,_ in failed}
        log["ideas"].append(note)
        try:
            if failed:
                check(not raw["premise"] and concept_key(raw["question"]) not in previous,
                      "repair requires a different direct verification")
            target,entry=_idea(deepcopy(graph),history,raw,table,support,global_mode)
        except ValueError as error:
            note["blocked"]=str(error)
            continue
        yield target,entry,raw,note


def _refresh(p, reader, graph, history, public, hints):
    global_mode=p.scope.mode=="global"
    scope=GLOBAL if global_mode else SOURCE

    def read(phase, rules, payload, end, limit):
        return automatic._read(p,reader,"turn_"+phase,scope+"\n"+rules,payload,end,limit)

    logs=[]
    # Draft on copies. Do not retain an unreviewed model route, even when
    # an unrelated candidate from this same response passes the critic.
    approved={}
    retired=set()
    batches=[]
    repair=None
    for page in study._packets(graph,public):
        data,table,support,waiting,effects,inferences=_packet(graph,history,page,hints)
        draft=read("reassess",RECONSIDER,dict(data,pending=list(waiting.values()),
                   earlier_inferences=inferences,latest=data["answers"][-1]),FORMAT,1280)
        log=dict(ideas=[],assessments=[])
        logs.append(log)
        candidates=[(target,entry,None,None) for target,entry in waiting.items()]
        candidates.extend(_propose(graph,history,draft,log,table,support,global_mode))
        if candidates:
            batches.append((data,table,support,candidates,effects,log))
        elif repair is None and log["ideas"] and "yes" in _votes(history).values():
            repair=data,table,support,effects,log
    # A single repair per turn, even on a multi-page portfolio. Never retry
    # a veto, an empty draft or a page when another page has a viable offer.
    if not batches and repair:
        data,table,support,effects,log=repair
        failed=[[v["question"],v["blocked"]] for item in logs for v in item["ideas"]]
        revised=read("revise",RECONSIDER+"\n"+REVISE,dict(data,blocked=failed),FORMAT,900)
        log["initial_review"]=log["review"]
        candidates=list(_propose(graph,history,revised,log,table,support,global_mode,failed=failed))
        batches.append((data,table,support,candidates,effects,log))
    for data,table,support,candidates,effects,log in batches:
        for detail,verdict,(target,entry,raw,note) in _assess(read,data,candidates,effects):
            value=0
            if verdict=="open":
                value=(graph.cards[target]["importance"] if raw is None else
                       graph.claims.get(target,{}).get("importance",3))
            log["assessments"].append(dict(question=entry[1],detail=detail,weight=value,verdict=verdict))
            if raw is None and verdict in ("settled","contradictory"):
                retired.add(target)
            if not value:
                continue
            if raw:
                raw=dict(raw,yes=detail[0],no=detail[1])
            if target in approved or any(concept_key(entry[1])==concept_key(o[0]) for o in approved.values()):
                continue
            approved[target]=(entry[1],value,raw,table,support,note)
    retained=set()
    for target in retired:
        # Retiring an offer does not manufacture a factual answer.
        graph.cards[target]["retired"]=True
        approved.pop(target,None)
    for target,(_,value,raw,table,support,note) in approved.items():
        if raw is not None:
            trial=deepcopy(graph)
            try:
                _idea(trial,history,raw,table,support,global_mode)
            except ValueError:
                continue
            graph=trial
            note["accepted"]=True
        graph.cards[target]["importance"]=value
        retained.add(target)
    # Closed cards can carry a prerequisite for a future turn. Only eligible
    # offers passed this round's independent review and may be served now.
    return graph,logs,retained


class AdaptiveSession(Session):
    """Stage one provider review per accepted answer. Preserve the tap on failure."""
    reviews_answers=True

    def __init__(self, portfolio, graph, *, reader, public, hints=(), guard=None):
        self._reader=reader
        self._public=frozenset(public)
        self._hints=tuple(hints)
        self._back=[]
        self._reviews=[]
        self._eligible=None
        self._pending=False
        self._busy=False
        super().__init__(portfolio,graph,guard=guard)
        if not self._graph.adaptive:
            self._graph.adaptive=True
            self._advance()

    def _fingerprint(self):
        return digest([super()._fingerprint(),self._pending,self._reviews,
                       sorted(self._public),self._hints,
                       sorted(self._eligible) if self._eligible is not None else None])

    def _ranked(self):
        self._current()
        if self._pending:
            return []
        cards=super()._ranked()
        if self._eligible is None:
            return cards
        cards=[c for c in cards if c["id"] in self._eligible]
        # Break a shared evidentiary dependency before pursuing a particular
        # interpretation of the same material. Unrelated subjects keep rank.
        for i,c in enumerate(cards):
            linked={v["claim"] for v in c["links"] if v["yes"]!=v["no"]}
            if c["kind"]=="assumption" and len(linked)>1:
                subjects={key(self._graph.claims[t]["subject"]) for t in linked}
                if all(key(v["subject"]) in subjects and v["kind"]=="verify" for v in cards[:i]):
                    cards.insert(0,cards.pop(i))
                    break
        return cards

    @property
    def pending(self):
        self._current()
        return self._pending

    def answer(self,token,choice):
        check(not self._busy and not self.pending,"unfinished review")
        old=self._graph,self._eligible
        super().answer(token,choice)
        self._history[-1]["exact"]=True
        self._back.append(old)
        self._pending=True
        self._advance()
        self.resume()

    def resume(self):
        check(not self._busy and self.pending,"no pending review")
        stamp=self.binding
        def read(body):
            check(stamp==self.binding)
            result=self._reader(body)
            check(stamp==self.binding)
            return result
        self._busy=True
        try:
            graph,answers=self.snapshot()
            graph,log,retained=_refresh(self.portfolio,read,graph,answers,self._public,self._hints)
            check(stamp==self.binding)
            self._graph=graph
            self._reviews.append(log)
            self._eligible=retained
            self._pending=False
            self._advance()
        finally:
            self._busy=False

    def undo(self):
        self._current()
        check(not self._busy and self._back,"no reversible answer")
        self._graph,self._eligible=self._back.pop()
        if not self._pending:
            self._reviews.pop()
        self._pending=False
        self._history.pop()
        self._advance()

    def inspect(self):
        view=super().inspect()
        answered={t["target"]:t["question"] for t in view["testimony"]}
        for a in view["assumptions"]:
            if a["id"] in answered:
                a["draft"]=a["statement"]
                a["statement"]=answered[a["id"]]
        return dict(view,pending=self.pending,reviews=deepcopy(self._reviews))
