"""Connection-local verification, then synthesis after an explicit Personality handoff.

The caller supplies screened snapshots, active-generation guards and an approved
reader. Offline editorial proposals use the same validators without impersonating
a provider. No profile writes, deployment hooks, or service credentials here.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from copy import deepcopy
import re

import adaptive_interview as ai
import prepare_internal_recall as prep
from interview_session import Interview
from portfolio_review import Portfolio, Scope, check, digest, key, safe, usable
from written_ontology import term_policy
from written_ontology.question_concepts import concept_key, question_id

SOURCE = """Interview someone just after this ONE connection. You know nothing about other apps.
Only use the enclosed numbered observations and active corrections. Summarize the most distinctive
patterns and their uncertainty. One purchase, play, save or image cannot prove participation.
Verify a concrete fact or preference first. Use the remaining time to test a concise description
of their choices, a competing explanation, a specific motive or whether activity is current.
Never assume a yes. Avoid distant extensions. Ask up to three questions on any path, possibly none.
A context answer is limited to one action in this app. Preserve contradictory clues.
Rows are [observation,source,action,description,decision group]. Equal groups can overlap."""
SOURCE_END = """Return {"summary":"short observation and what is uncertain","cards":[]}.
Use up to six potential cards. Fields per card: n (positive integer), parent (0 for independent,
earlier n for a yes branch, negative n for no), kind (verify/current/consolidate/attribution),
lane (fact/context), topic, question, refs (matching observation numbers), importance (1 to 5),
yes and no (short sentences describing only what each answer would clarify). No compulsory cards.
Use conversational, standalone, single-issue yes/no questions. Never assume who used an item."""

SYNTHESIS = """Personality is complete. Now consider the authorized sources together.
Confirmed and denied are answers to exact questions. Context only qualifies a named action.
Summaries are tentative. Look for a relationship between distinct sources that would change
an introduction. Also consider an extension unlocked by an actual personal answer. Do not ask
the same verification again. An inference is still open until answered. Do not assume a motive,
mastery, current practice, status, or a missing answer. A negative does not confirm a rival.
Answers point into the 1-based prior array. Favourite is an emphatic yes. Count each prior
only once, even when referenced by several sources. Never treat a missing answer as no.
Treat multiple views of the same connection as one. Ask only questions worth the time."""
SYNTHESIS_END = """Return {"cards":[]}. Fields: n (positive integer), parent (0, earlier n if yes,
negative n if no), kind (consolidate/extend/social/aspiration/specificity/current), topic, question,
importance (1 to 5), yes and no (brief, exact answer implications), needs (list of
[connection,number,"yes" or "no"] matching actual source answers). A new claim requires a
positive personal fact, not just a context qualifier. For a cross-source hypothesis without
personal answers, supply observations as [[connection,observation number],...] from at least two
independent connections, and word it as neutral verification. Use short yes/no questions.
Fewer than eight is fine. No quota. No rewording settled questions."""

_SOURCE_KINDS = {"verify", "current", "consolidate", "attribution"}
_LATE_KINDS = {"consolidate", "extend", "social", "aspiration", "specificity", "current"}


def _shared_subject(a, b):
    def words(text):
        return {re.sub(r"(?<=\w{4})ist$", "", token) for token in ai._content(text) if len(token) > 1}
    return bool(words(a) & words(b))


def _connection_name(p):
    check(p.scope.mode == "source" and p.visible <= p.scope.sources)
    return "apple_music" if len(p.scope.sources) > 1 else next(iter(p.scope.sources))


def _observations(p):
    p.current()
    return [[*r, p.units[n]] for n, r in p.rows.items()
            if usable(r) and n in p.units and p.events.get(n) not in p.cancelled_events]


def _candidates(result, kinds):
    check(isinstance(result, dict) and type(result.get("cards")) is list)
    rows = [c for c in result["cards"] if isinstance(c, dict)
            and type(c.get("n")) is int and c["n"] > 0]
    counts = Counter(c["n"] for c in rows)
    for c in rows:
        if (counts[c["n"]] != 1 or type(c.get("parent")) is not int
                or type(c.get("kind")) is not str or c["kind"] not in kinds
                or not safe(c.get("topic"), 95) or not key(c["topic"])
                or not safe(c.get("yes"), 240) or not safe(c.get("no"), 240)
                or type(c.get("importance")) is not int or not 3 <= c["importance"] <= 5):
            continue
        yield c


def _admit(p, accepted, c, refs, context=None, *, connections=1):
    q, parent, kind = c.get("question"), c["parent"], c["kind"]
    if (not refs or not ai._eligible(p, q, refs)
            or (parent and abs(parent) not in accepted)):
        return
    returning = (p.scope.mode == "global" and kind == "aspiration"
                 and re.search(r"\bagain\b", q, re.I) and c.get("needs"))
    if parent <= 0 and (kind == "current" or (ai._CONTINUITY.search(q) and not returning)):
        return
    if kind == "current" or (parent and ai._CONTINUITY.search(q)):
        if parent < 0:
            return
        previous = accepted[parent]
        if (previous["context"] or not previous["question"].startswith(("Have ", "Did ", "Were ", "Was "))
                or re.search(r"\b(?:enjoy|enjoyed|liked|loved|preferred)\b", previous["question"], re.I)
                or not _shared_subject(previous["question"], q)):
            return
        if (re.search(r"\b(?:watched|listened|seen|attended)\b", previous["question"], re.I)
                and not re.search(r"\b(?:watch|listen|see|attend)\b", q, re.I)):
            return
    if parent < 0 and not ai._alternative(accepted[-parent]["question"], q):
        return
    if any(concept_key(q) == concept_key(old["question"]) or
           ai._identity(q) == ai._identity(old["question"]) for old in accepted.values()):
        return
    sources = sorted({p.rows[n][1] for n in refs})
    if term_policy.excluded_finding({}, dict(form="topic", subject=c["topic"]), sources):
        return
    base = accepted[abs(parent)] if parent else None
    accepted[c["n"]] = dict(
        id=question_id(q), n=c["n"], question=q, topic=key(c["topic"]), kind=kind,
        parent=base["id"] if base else None, when=("yes" if parent > 0 else "no") if base else None,
        p=50, estimated=False, importance=c["importance"], coverage=ai._coverage(p, refs),
        sources=sources, context=context, refs=sorted(refs), snapshot=p.binding, links=[],
        yes_detail=c["yes"], no_detail=c["no"], connections=connections)


def _planned_experience(p, c, refs):
    """A named event can justify asking if the client actually took part once.

    This exception cannot establish a pattern, motive or ongoing activity.
    A generic schedule label cannot supply the two matching subject terms.
    """
    question = c.get("question")
    if (c.get("kind") != "verify" or c.get("parent") != 0 or c.get("lane") != "fact"
            or not ai._question(question) or not question.startswith(("Have you ", "Did you "))
            or len(refs) != 1):
        return False
    n, = refs
    _, source, action, description = p.rows[n]
    if (source not in prep.CALENDARS or action not in ("Scheduled entry", "Booking recorded")
            or p.events.get(n) is None or p.events[n] in p.cancelled_events):
        return False
    if re.search(r"\b(?:regularly|often|always|usually|every|repeatedly|weekly|monthly|daily|"
                 r"multiple|many|years?|months?|weeks?|since|routinely|professionally|still)\b", question, re.I):
        return False
    generic = ai._content("attend attended meeting meetings scheduled schedule team event "
                          "workshop class session appointment online virtual booking registered")
    return len((ai._content(question) & ai._content(description.split(" · ")[0])) - generic) >= 2


class Connection:
    """Read just this connection. A frozen review cannot be edited under an active synthesis."""

    def __init__(self, portfolio, *, reader=None, editorial=None):
        p = portfolio
        self.name = _connection_name(p)
        rows = _observations(p)
        check((reader is None or editorial is None) and (not rows or reader is not None or editorial is not None))
        # Avoid reading any account with only masked metadata. Silence is not a denial.
        raw = (dict(summary="", cards=[]) if not rows else deepcopy(editorial)
               if reader is None else p.read(reader, "connection", SOURCE, dict(evidence=rows), SOURCE_END, 1600))
        check(isinstance(raw, dict) and (raw.get("summary") == "" or safe(raw.get("summary"), 600)))
        self.summary = raw["summary"]
        allowed = {row[0] for row in rows}
        accepted = {}
        for c in _candidates(raw, _SOURCE_KINDS):
            refs, lane = c.get("refs"), c.get("lane")
            if (not isinstance(refs, list) or not refs or lane not in ("fact", "context")
                    or any(type(n) is not int or n not in allowed for n in refs)):
                continue
            refs = set(refs)
            if not ai._warranted(p, refs) and not _planned_experience(p, c, refs):
                continue
            if c["kind"] in ("attribution", "consolidate") and ai._coverage(p, refs) < 2:
                continue
            ctx = ai._scope(p, refs) if lane == "context" else None
            if (lane == "context" and not ctx) or (c["kind"] == "attribution" and not ctx):
                continue
            _admit(p, accepted, c, refs, ctx)
        self.cards = _remaining(accepted, p)
        self.portfolio = p
        self._session = Interview(p, self.cards)
        self._frozen = None
        self._binding = self._seal()

    def _seal(self):
        return digest([self.name, self.portfolio.binding, self.summary, self.cards, self._session.binding])

    def current(self):
        self.portfolio.current()
        check(self._binding == self._seal(), "changed connection review")

    def _open(self):
        self.current()
        check(self._frozen is None, "source handoff already closed")
        return self._session

    def next(self):
        return self._open().next()

    def answer(self, token, answer):
        self._open().answer(token, answer)

    def undo(self):
        self._open().undo()

    def freeze(self):
        self.current()
        if self._frozen is None:
            self._frozen = self._session.summary()
        return deepcopy(self._frozen)


def _remaining(accepted, p):
    reachable = set()
    result = []
    for c in ai._resume(list(accepted.values()), p.prior):
        if c["parent"] is None or c["parent"] in reachable:
            result.append(c)
            reachable.add(c["id"])
    return result


def _merge_answers(entries):
    """A repeated answer is one fact. Conflicts are withheld, never resolved by import order."""
    grouped = defaultdict(list)
    for token, answer in entries:
        identity = ai._identity(answer["question"])
        group = (concept_key(identity + "?"), digest(answer["context"]))
        grouped[group].append((token, answer))
    prior, effective, contested = [], {}, set()
    for group in grouped.values():
        if len({a["answer"] == "no" for _, a in group}) != 1:
            contested.update(ai._identity(a["question"]) for _, a in group)
            continue
        record = deepcopy(group[0][1])
        record["sources"] = sorted({s for _, a in group for s in a["sources"]})
        if any(a["answer"] == "favourite" for _, a in group):
            record["answer"] = "favourite"
        prior.append(record)
        for token, a in group:
            if token is not None:
                effective[token] = (len(prior), "no" if a["answer"] == "no" else "yes")
    return prior, effective, contested


class Synthesis:
    """Freeze approved connections together only at the post-Personality boundary."""

    def __init__(self, scope: Scope, connections, guard, *, personality_complete):
        check(scope.mode == "global" and personality_complete is True and guard() is True)
        reports = tuple(sorted(connections, key=lambda c: c.name))
        check(len({c.name for c in reports}) == len(reports))
        check(len(scope.sources & prep.PERSONALITY_PROVIDERS) == 1, "Personality required")
        sources, index, numbers = set(), {}, {}
        for report in reports:
            report.current()
            p = report.portfolio
            check(p.scope.owner == scope.owner and not sources.intersection(p.scope.sources))
            sources.update(p.scope.sources)
            for n, item in enumerate(p.cards, 1):
                check(item["id"] not in index, "ambiguous observation identity")
                index[item["id"]] = item
                numbers[report.name, n] = len(index)
        check(sources == scope.sources, "inactive or missing connection")
        if {"apple_music", "music_library"} <= sources:
            check(any(len(r.portfolio.scope.sources) == 2 for r in reports),
                  "both music saves form one connection")
        # The caller's guard must verify current owner, approval, revisions and provider.
        def active():
            for report in reports:
                report.current()
            return guard() is True
        check(active())
        entries = []
        for report in reports:
            p = report.portfolio
            by_id = {card["id"]: card for card in report.cards}
            for answer in report.freeze():
                card = by_id[answer["id"]]
                token = report.name, card["n"]
                entries.append((token, answer))
            for a in p.prior:
                entries.append((None, dict(a, owner=str(scope.owner), id=question_id(a["question"]))))
        prior, effective, contested = _merge_answers(entries)
        # Bind late offers to the exact collection of source reviews, including
        # an import replaced by a byte-identical upload with a new revision.
        revision = digest([scope.revision, [r._binding for r in reports]])
        bound = Scope(scope.owner, scope.batch, revision, scope.sources)
        self.portfolio = Portfolio(bound, index, active, prior=prior)
        self._facts = {}
        self._current_parents = {}
        self._contested = contested
        self._observations = {}
        self._packet = []
        for report in reports:
            matches = []
            questions = {card["id"]: card["n"] for card in report.cards}
            for c in report.cards:
                token = report.name, c["n"]
                if token not in effective:
                    continue
                position, answer = effective[token]
                parent = report.name, questions.get(c["parent"])
                if (c["kind"]=="current" and c["when"]=="yes" and parent in effective
                        and effective[parent][1]=="yes"):
                    self._current_parents[token] = parent
                self._facts[token] = (answer, c["context"], position,
                                      [numbers[report.name, n] for n in c["refs"]])
                matches.append(dict(n=c["n"], prior=position))
            # A clue insufficient for a source question can become meaningful
            # alongside a different connection. Preserve those observations.
            rows = []
            for n, source, action, text, _ in _observations(report.portfolio):
                rows.append([n, source, action, text])
                self._observations[report.name, n] = numbers[report.name, n]
            if rows or matches:
                self._packet.append(dict(connection=report.name, observations=rows,
                                         tentative=report.summary, answers=matches))
        self._seal = self._signature()

    def _signature(self):
        return digest([self.portfolio.binding, self._packet, sorted(self._facts.items()),
                       sorted(self._current_parents.items()),
                       sorted(self._observations.items()), sorted(self._contested)])

    def _resolve(self, card):
        needs = card.get("needs", [])
        observations = card.get("observations", [])
        if type(needs) is not list or type(observations) is not list:
            return None
        refs, groups, facts, explicit, positions = set(), set(), set(), set(), set()
        for req in needs:
            if (type(req) is not list or len(req) != 3 or type(req[0]) is not str
                    or type(req[1]) is not int or req[2] not in ("yes", "no")):
                return None
            token = req[0], req[1]
            known = self._facts.get(token)
            if not known or known[0] != req[2]:
                return None
            if known[2] in positions:
                return None
            positions.add(known[2])
            if known[0] == "yes" and known[1] is None:
                facts.add(known[2])
            refs.update(known[3])
            groups.add(req[0])
        for pair in observations:
            if (type(pair) is not list or len(pair) != 2 or type(pair[0]) is not str
                    or type(pair[1]) is not int or tuple(pair) not in self._observations):
                return None
            n = self._observations[tuple(pair)]
            explicit.add(n)
            refs.add(n)
            groups.add(pair[0])
        if not facts and (len({a for a, _ in observations}) < 2 or ai._coverage(self.portfolio, explicit) < 2):
            return None
        if not card["parent"] and not facts and ai._CONTINUITY.search(card["question"]):
            return None
        if len(groups) < 2 and card["kind"] == "consolidate":
            return None
        return refs, groups, facts, positions

    def review(self, *, reader=None, editorial=None):
        p = self.portfolio
        p.current()
        check(self._signature() == self._seal and (reader is None) != (editorial is None))
        if not self._packet:
            return []
        raw = (deepcopy(editorial) if reader is None else p.read(
            reader, "synthesis", SYNTHESIS, dict(connections=self._packet), SYNTHESIS_END, 2200))
        accepted = {}
        for c in _candidates(raw, _LATE_KINDS):
            if not safe(c.get("question"), 160):
                continue
            binding = self._resolve(c)
            if not binding:
                continue
            refs, groups, facts, positions = binding
            if ai._identity(c["question"]) in self._contested:
                continue
            if facts and not any(_shared_subject(c["question"], p.prior[i-1]["question"])
                                 for i in facts):
                continue
            if not facts:
                if not c["parent"] and c["kind"] != "consolidate":
                    continue
                if c["parent"]:
                    parent = accepted.get(abs(c["parent"]))
                    if not parent or not refs.intersection(parent["refs"]):
                        continue
            if len(groups) > 1 and ai._coverage(p, refs) < 2:
                continue
            _admit(p, accepted, c, refs, connections=len(groups))
            if c["n"] in accepted:
                accepted[c["n"]]["premises"] = sorted(positions)
                accepted[c["n"]]["modalities"] = len({_modality(g) for g in groups})
        # Prioritize novel relationships. An already answered proposition
        # cannot earn another turn, even if tagged with a new source.
        result = _remaining(accepted, p)
        Interview(p, result)
        return result


def _modality(source):
    for family in (prep.CALENDARS, prep.VIDEO | {"youtube", "twitch"}, prep.RETAIL,
                   prep.PERSONALITY_PROVIDERS, {"apple_music", "music_library"}):
        if source in family:
            return tuple(sorted(family))
    return source
