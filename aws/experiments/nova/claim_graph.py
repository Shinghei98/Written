"""Private, in-memory interview over explicit claims and defeasible support.

Only an answer to a proposition changes its truth status. Losing support for
a claim is different from denying it. No model or storage calls on a tap.
"""
from __future__ import annotations

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass, field
import re
from uuid import uuid4

import adaptive_interview as ai
import staged_interview as st
from claim_ranking import rank
from portfolio_review import check, digest, key, safe
from written_ontology import term_policy
from written_ontology.question_concepts import concept_key, question_id

# Normalized temporal semantics. Frequency belongs to the habit proposition.
TIME = dict(experience="ever", habit="regularly now", interest="now",
            following="actively now", preference="now", aspiration="future")
FORMS = frozenset("person group organization work activity concept object place event character".split())


def identity(relation, form, subject):
    check(type(relation) is str and relation in TIME and type(form) is str and form in FORMS)
    check(safe(subject,95) and key(subject))
    check(relation != "habit" or form == "activity", "a habit must name an activity")
    return "C" + digest([relation,form,key(subject),TIME[relation]])[:24]


def _importance(value):
    check(type(value) is int and 1 <= value <= 5)
    return value


def _votes(testimony):
    values = defaultdict(set)
    for item in testimony:
        check(isinstance(item,dict) and item.get("answer") in ("yes","no","skip","favourite")
              and type(item.get("target")) is str,"invalid testimony")
        if item["answer"] != "skip":
            values[item["target"]].add("no" if item["answer"]=="no" else "yes")
    return {k:next(iter(v)) if len(v)==1 else "contested" for k,v in values.items()}


def _status(vote):
    return {"yes":"confirmed","no":"denied","contested":"contested"}.get(vote,"unresolved")


def _about(question,subject):
    def terms(text):
        # The common tokenizer strips inflections, leaving a doubled final
        # consonant in some gerunds. Avoid folding short unrelated words.
        return {re.sub(r"(?<=\w{3})([b-df-hj-np-tv-z])\1$",r"\1",word)
                for word in ai._content(text)}
    return st._shared_subject(question,subject) or bool(terms(question)&terms(subject))


def _wording(c,q):
    check(_about(q,c["subject"]),"different subject")
    activity=c["form"]=="activity"
    if c["relation"]=="experience":
        check(q.startswith(("Have you ","Did you ","Were you ","Was your ")))
    if c["relation"]=="habit":
        check(q.startswith(("Are you ","Do you ","Is your ")) and
              re.search(r"\b(regularly|routine|routinely|often|usually|weekly|daily|habit|regular)\b",q,re.I),
              "habit requires ongoing frequency")
    if activity and c["relation"] in ("experience","habit"):
        # An action in a different role cannot verify personal participation.
        for role in (r"watch\w*|observ\w*|view\w*", r"teach\w*|taught|instruct\w*",
                     r"listen\w*",r"attend\w*",r"enjoy\w*|lik(?:e|ing)\w*|prefer\w*",
                     r"plan\w*|intend\w*|hop(?:e|ing)\w*|want\w*"):
            pattern=r"\b(?:"+role+r")\b"
            check(bool(re.search(pattern,q,re.I)) == bool(re.search(pattern,c["subject"],re.I)),
                  "question changes the role")


@dataclass
class Graph:
    # Keys are internal identities. Observation references are disjoint from
    # aggregate IDs and neither claims nor testimony can enter this index.
    evidence: dict
    aggregates: list
    claims: dict = field(default_factory=dict)
    premises: dict = field(default_factory=dict)
    routes: dict = field(default_factory=dict)
    cards: dict = field(default_factory=dict)
    adaptive: bool = False

    def _refs(self, refs):
        check(isinstance(refs,(tuple,list)) and refs and
              all(type(r) is str and r in self.evidence and
                  self.evidence[r]["eligible"] and self.evidence[r]["kind"]=="observation" for r in refs),
              "an inference needs eligible original observations")
        return sorted(set(refs))

    def units(self, refs):
        return sorted({self.evidence[r]["unit"] for r in refs})

    def claim(self, relation, form, subject, importance):
        target = identity(relation,form,subject)
        value = _importance(importance)
        if target in self.claims:
            value = max(value,self.claims[target]["importance"])
        self.claims[target] = dict(id=target,relation=relation,form=form,subject=subject,
                                   time=TIME[relation],importance=value)
        return target

    def assumption(self, statement, refs):
        check(safe(statement,240) and key(statement))
        refs = self._refs(refs)
        actions = {(self.evidence[r]["source"], self.evidence[r]["action"]) for r in refs}
        check(len(actions)==1, "a context interpretation belongs to one action")
        source,action = actions.pop()
        target = "A"+digest([key(statement),source,action,refs])[:24]
        self.premises[target]=dict(id=target,statement=statement,source=source,action=action,refs=refs)
        return target

    def infer(self, claim, refs, logic, alternative, *, assumptions=(), against=(), needs=(), basis=()):
        check(claim in self.claims and safe(logic,240) and safe(alternative,180)
              and key(logic)!=key(alternative))
        # A confirmed personal answer can independently motivate a new inquiry.
        # Do not recycle the observations that originally prompted that answer.
        check(isinstance(basis,(tuple,list)) and all(type(t) is str and t in self.claims
              and dict(needs).get(t)=="yes" for t in basis))
        refs = [] if basis and refs==[] else self._refs(refs)
        opposed = self._refs(against) if against else []
        check(not set(self.units(refs)).intersection(self.units(opposed)),
              "one decision cannot also count as independent counterevidence")
        check(all(a in self.premises and set(self.premises[a]["refs"])<=set(refs)
                  for a in assumptions))
        # Dependencies are exact owner answers, never transitive model beliefs.
        check(all(c in self.claims and c!=claim and v in ("yes","no") for c,v in needs))
        check(len(dict(needs))==len(needs))
        c = self.claims[claim]
        if c["relation"]=="habit":
            past = identity("experience",c["form"],c["subject"])
            check(dict(needs).get(past)!="no","a habit requires experience")
        sources = {self.evidence[r]["source"] for r in refs}
        if basis:
            sources.update(r["source"] for r in self.evidence.values() if r["eligible"])
        check(not term_policy.excluded_finding(dict(type=c["form"],term=c["subject"]),
              dict(form="topic",subject=c["subject"]),sources), "excluded subject")
        route = dict(claim=claim,refs=refs,against=opposed,assumptions=sorted(set(assumptions)),
                     needs=sorted([list(n) for n in needs]))
        if basis:
            route["basis"]=sorted(set(basis))
        rid = "I"+digest(route)[:24]
        self.routes[rid] = dict(route,id=rid,logic=logic,alternative=alternative)
        return rid

    def related(self, target):
        return [r for r in self.routes.values() if r["claim"]==target or target in r["assumptions"]]

    def anchor(self, target, question, importance, *, gates=(), yes, no, p=None):
        routes = self.related(target)
        check(routes and ai._question(question) and safe(yes,200) and safe(no,200))
        check(key(yes)!=key(no) and not ai._UNRESOLVED.search(question))
        check(p is None or type(p) in (float,int) and 0 <= p <= 1)
        check(all(g!=target and (g in self.claims or g in self.premises) and vote in ("yes","no")
                  for g,vote in gates) and len(dict(gates))==len(gates))
        direct = target in self.claims
        claim = self.claims[target] if direct else max(
            (self.claims[r["claim"]] for r in routes), key=lambda c:c["importance"])
        check(claim["form"] not in ("person","group"), "no identity swipes in this study")
        if direct:
            _wording(claim,question)
            if claim["relation"]=="habit":
                check(identity("experience",claim["form"],claim["subject"]) in self.claims,
                      "verify experience before habit")
        continuity = bool(ai._CONTINUITY.search(question))
        if continuity:
            check(direct and claim["relation"]=="habit","continuity must concern an activity")
            check(identity("experience",claim["form"],claim["subject"]) in self.claims,
                  "continuity needs matching past experience")
        refs = sorted({r for route in routes for r in route["refs"]}) if direct else self.premises[target]["refs"]
        self.cards[target] = dict(id=target,question=question,kind="verify" if direct else "assumption",
            relation=claim["relation"],subject=claim["subject"],importance=_importance(importance),
            gates=[list(g) for g in gates],continuity=continuity,p=p,units=self.units(refs),
            refs=refs,yes_detail=yes,no_detail=no)

    def _dependency(self, route):
        c = self.claims[route["claim"]]
        if c["relation"]=="habit":
            past = identity("experience",c["form"],c["subject"])
            if past in self.claims:
                return past

    def withdrawals(self, testimony):
        """Disputed choices stay visible but cannot independently support a new personal reading."""
        if not self.adaptive:
            return {}
        votes=_votes(testimony)
        return {unit:k for k,a in self.premises.items() if votes.get(k) in ("no","contested")
                for unit in self.units(a["refs"])}

    def evaluate(self, testimony):
        votes = _votes(testimony)
        check(all(t["target"] in self.claims or t["target"] in self.premises for t in testimony),
              "unknown testimony")
        states, paths = {}, {}
        support = defaultdict(list)
        withdrawn=self.withdrawals(testimony)
        for rid,r in self.routes.items():
            required = dict(r["needs"])
            required.update({a:"yes" for a in r["assumptions"]})
            if previous := self._dependency(r):
                required[previous]="yes"
            closed = [k for k,v in required.items() if k in votes and votes[k]!=v]
            if withdrawn:
                closed=sorted(set(closed)|{withdrawn[u] for u in self.units(r["refs"]) if u in withdrawn})
            pending = [k for k in required if k not in votes]
            active=not closed and not set(r.get("basis",())).intersection(pending)
            paths[rid] = dict(active=active,blocked_by=closed,open=pending,
                              awaiting=[k for k in pending if k in self.claims],
                              resolved=[k for k in required if k not in pending and k not in closed])
            if active:
                support[r["claim"]].append(rid)
        for target in self.claims:
            active = sorted(support[target])
            units = self._support_units(active)
            opposing = self.units([n for i in active for n in self.routes[i]["against"]])
            status = _status(votes.get(target))
            if status=="unresolved":
                status = "unsupported" if not active else "contested" if opposing else "inferred"
                if status=="inferred" and all(paths[i]["awaiting"] for i in active):
                    status="pending"
            states[target] = dict(status=status,active=active,units=units,against=opposing,
                                  resolved=sorted({k for i in active for k in paths[i]["resolved"]}))
        return dict(claims=states, assumptions={a:_status(votes.get(a)) for a in self.premises},
                    inferences=paths)

    def _support_units(self, routes):
        observed = self.units([n for i in routes for n in self.routes[i]["refs"]])
        return observed + sorted({"T"+t for i in routes for t in self.routes[i].get("basis",())})

    def ready(self, testimony, state):
        votes = _votes(testimony)
        asked = {t["target"] for t in testimony}
        prompts = {concept_key(t["question"]) for t in testimony}
        result = set()
        for target, card in self.cards.items():
            if card.get("retired"):
                continue
            if target in asked or concept_key(card["question"]) in prompts:
                continue
            if self.adaptive and target in self.claims:
                c=self.claims[target]
                if c["form"]=="activity" and c["relation"] in ("interest","preference"):
                    past=identity("experience",c["form"],c["subject"])
                    if votes.get(past) in ("no","contested"):
                        continue
            if not all(votes.get(k)==v for k,v in card["gates"]):
                continue
            for r in self.related(target):
                if r["claim"] in votes or not state["inferences"][r["id"]]["active"]:
                    continue
                if any(votes.get(k)!=v for k,v in r["needs"]):
                    continue
                past = self._dependency(r)
                if past and votes.get(past)!="yes" and card["kind"]=="verify":
                    continue
                result.add(target)
                break
        return result

    def options(self, testimony):
        state = self.evaluate(testimony)
        available = self.ready(testimony,state)
        options = []
        for target in sorted(available):
            card = self.cards[target]
            effects = {}
            for vote in ("yes","no"):
                trial = testimony+[dict(target=target,question=card["question"],answer=vote)]
                after = self.evaluate(trial)
                ready = self.ready(trial,after)
                for k,old in state["claims"].items():
                    if k==target:
                        continue
                    updated = after["claims"][k]
                    change = _change(old,updated,k in available,k in ready)
                    if change!="unchanged":
                        link = effects.setdefault(k,dict(claim=k,importance=self.claims[k]["importance"],
                            units=old["units"],yes="unchanged",no="unchanged"))
                        link[vote]=change
            refs=card["refs"]
            units=self.units(refs)
            if card["kind"]=="verify":
                active=[i for i in state["claims"][target]["active"] if not state["inferences"][i]["awaiting"]]
                refs=sorted({n for i in active for n in self.routes[i]["refs"]})
                units=self._support_units(active)
            options.append(dict(card,refs=refs,units=units,links=list(effects.values())))
        return options


def _change(before, after, was_ready, now_ready):
    if before["status"] in ("confirmed","denied"):
        return "unchanged"
    if before["status"]!=after["status"] and after["status"] in ("unsupported","contested"):
        return after["status"]
    if was_ready!=now_ready:
        return "opened" if now_ready else "closed"
    if set(before["active"])-set(after["active"]):
        return "weakened"
    if set(after["resolved"])-set(before["resolved"]):
        return "strengthened"
    return "unchanged"


class Session:
    """Own a sealed graph and reversible testimony. Only current offers can be answered."""

    def __init__(self, portfolio, graph, *, guard=None):
        portfolio.current()
        self.portfolio = portfolio
        self._graph = deepcopy(graph)
        self._guard = guard if guard is not None else portfolio.current
        self._prior = []
        self._history = []
        self._nonce = uuid4().hex
        self._epoch = 0
        self._seal = self._fingerprint()
        self._current()

    @classmethod
    def _after(cls, portfolio, graph, sources, guard, **options):
        session = cls(portfolio, graph, guard=guard, **options)
        session._prior = [t for source in sources for t in source.snapshot()[1]]
        session._advance()
        return session

    def _fingerprint(self):
        return digest([self.portfolio.binding,self.portfolio.scope.binding(),vars(self._graph),
                       self._prior,self._history,self._epoch,self._nonce])

    def _current(self):
        self.portfolio.current()
        check(self._guard() is not False and self._seal==self._fingerprint(),"interview changed")

    @property
    def binding(self):
        self._current()
        return self._seal

    def snapshot(self):
        self._current()
        return deepcopy(self._graph), deepcopy(self._prior+self._history)

    def _ranked(self):
        self._current()
        if len(self._history)>=self.portfolio.scope.limit:
            return []
        candidates = self._graph.options(self._prior+self._history)
        candidates = [c for c in candidates if c["p"] not in (0,1)
                      and (c["kind"]=="verify" or any(x["yes"]!=x["no"] for x in c["links"]))]
        last = self._graph.cards[self._history[-1]["target"]] if self._history else None
        return rank(candidates,first=not self._history,prior_subject=last["subject"] if last else None)

    def _offer(self):
        cards = self._ranked()
        if cards:
            card = cards[0]
            return card, digest([self.binding,card["id"],question_id(card["question"])])
        return None,None

    def next(self):
        card, token = self._offer()
        return dict(id=token,question=card["question"]) if card else None

    def answer(self, token, choice):
        card, expected = self._offer()
        check(card and token==expected and choice in ("yes","no","favourite","skip"),"invalid offer or answer")
        # A skip is retained for scheduling and replay, never as a truth value.
        self._history.append(dict(kind="skip" if choice=="skip" else "testimony",
            target=card["id"],question=card["question"],answer=choice,
            scope=self.portfolio.binding,refs=card["refs"][:]))
        self._advance()

    def _advance(self):
        self._epoch+=1
        self._seal=self._fingerprint()
        self._current()

    def undo(self):
        self._current()
        check(self._history,"no answer in this session")
        self._history.pop()
        self._advance()

    def inspect(self):
        """Private diagnostic view. Claims, original evidence, and answers stay separate."""
        graph, history = self.snapshot()
        state = graph.evaluate(history)
        return dict(observations=list(graph.evidence.values()),aggregates=graph.aggregates,
            claims=[dict(c,**state["claims"][k]) for k,c in graph.claims.items()],
            assumptions=[dict(a,status=state["assumptions"][k]) for k,a in graph.premises.items()],
            inferences=[dict(r,**state["inferences"][i]) for i,r in graph.routes.items()],
            testimony=history,ranked=self._ranked())
