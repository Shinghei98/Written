"""One session-local music selector. No stored order, prior answers or network."""
from collections import Counter, defaultdict
from datetime import date
from written_ontology.v1.claims import digest
from dataclasses import dataclass
from enum import Enum
from math import isfinite
from statistics import fmean

import card_learning
import music_catalogue
import music_motivation
from written_ontology import public_names


class Strategy(Enum):
    ACTIVE = "active"
    OVERLAP = "overlap"
    DIVERSE = "diverse"  # Older receipts use this tag. Same ranking as OVERLAP.


@dataclass(frozen=True)
class Candidate:
    score: float
    role: str
    action: str
    releases: frozenset
    genres: tuple
    area: str = ""

    def features(self):
        return {"role": (self.role,), "action": (self.action,),
                "choices": ("multiple" if len(self.releases) > 1 else "single",),
                "genre": self.genres}


def _role(name, ids, metadata, choices):
    pair = public_names.pair(name)
    english, original = (pair.english, pair.original) if pair else (public_names.display(name), "")
    support = defaultdict(set)
    for i in ids:
        m = metadata[i]
        if not m or m[0] != "track" or not m[5] or not choices[i]:
            continue
        classical = any(word in m[5].casefold() for word in ("classical", "orchestral"))
        style = "classical" if classical else "modern"
        for credit, role in ((m[2], "performer"), (m[3], "composer" if classical else "songwriter")):
            if credit and music_catalogue.credited(credit, english, original):
                support[style + "." + role].add(choices[i])
    return min(support, key=lambda k: (-len(support[k]), k), default="unknown")


def prepare(records, terms, subjects, resolved, *, as_of):
    """Score a single verified inventory once. Only subjects are playable.

    All eligible catalogue terms can compete for support. Subject names resolve
    printed credits only. The scorer never receives answer or sampling features.
    """
    records = list(records)
    if not subjects.keys() <= terms.keys():
        raise ValueError("Missing music proposal")
    result = music_motivation.rank(records, terms, resolved, as_of=as_of)
    choices = result["choice_by_id"]
    index = {r["id"]: r for r in records}
    metadata = {i: music_catalogue.metadata(index[i]) for i in choices}
    genres = defaultdict(set)
    for key, (kind, refs) in terms.items():
        if kind == "genre":
            for i in refs:
                genres[i].add(key)
    cards = {}
    for key, name in subjects.items():
        row = result["scores"][key]
        ids = [i for i in row["ids"] if i in choices]
        actions = {index[i]["action"] for i in ids}
        action = next((a for a in ("Explicit like", "Playlist addition", "Playlist item",
                                   "Recently played") if a in actions), "library")
        releases = frozenset(choices[i] for i in ids if choices[i])
        if row["kind"] == "genre":
            role, tags, area = "genre", (key,), key
        else:
            role = _role(name, ids, metadata, choices)
            links = defaultdict(set)
            for i in ids:
                if choices[i]:
                    for genre in genres[i]:
                        links[genre].add(choices[i])
            tags = tuple(sorted(links))
            # One coverage unit at most. A multi-genre artist cannot claim credit
            # for every genre. Break equal release counts by stable term ID.
            area = min(tags, key=lambda g: (-len(links[g]), g), default="")
        cards[key] = Candidate(row["song_first"], role, action, releases, tags, area)
    return cards


def arrange(questions, evidence, catalogue, *, session, strategy=Strategy.OVERLAP, styles=None):
    """Use the same candidate projection for early and sealed cards.

    Reviewed genres contribute evidence to the same projection without taking
    slots. Keep other questions, including affiliated works, in deck order.
    """
    records = {r["id"]: r for r in evidence if r["source"] in music_catalogue.SOURCES}
    slots, terms, subjects = [], {}, {}
    for key, ids in (styles or {}).items():
        refs = [i for i in ids if i in records]
        if refs:
            terms[key] = ("genre", refs)
    for pos, q in enumerate(questions):
        kind = {"group": "group", "solo": "person"}.get(q["form"])
        if not kind:
            continue
        refs = [i for i in q["evidence_ids"] if i in records]
        if not refs:
            continue
        slots.append(pos)
        terms[q["id"]] = (kind, refs)
        subjects[q["id"]] = q.get("public_name") or q["subject"]
    if not slots:
        return
    ids = {i for _, refs in terms.values() for i in refs}
    days = {questions[pos]["ontology_trace"]["as_of"] for pos in slots}
    day, = days
    candidates = prepare([records[i] for i in sorted(ids)], terms, subjects,
                         catalogue, as_of=date.fromisoformat(day))
    rows = []
    for pos in slots:
        q = questions[pos]
        c = candidates[q["id"]]
        # Fixed point survives PostgreSQL JSONB canonicalization of signed receipts.
        q["music_rank"] = dict(id=q["id"], session=session, strategy=strategy.value,
                                score=round(c.score * 1_000_000_000), role=c.role, action=c.action,
                                releases=sorted(digest([session, r]) for r in c.releases),
                                genres=list(c.genres), area=c.area)
        rows.append(q)
    rows.sort(key=lambda q: (-q["music_rank"]["score"], q["id"]))
    for pos, q in zip(slots, rows, strict=True):
        questions[pos] = q


def _overlap(left, right):
    """Only the same releases in the same role repeat a confirmed answer."""
    if left.role == "unknown" or left.role != right.role:
        return 0.
    union = left.releases | right.releases
    return .5 * len(left.releases & right.releases) / len(union) if union else 0.


@dataclass(frozen=True)
class Pick:
    id: str
    priority: float
    feedback: float
    overlap: float
    covered: int


class Session:
    """Choose one card, then reveal only its answer. Start empty on every run."""
    def __init__(self, cards, strategy):
        self.strategy = Strategy(strategy)
        self.remaining = dict(cards)
        self._counts = defaultdict(Counter)
        self._weights = {}
        self._overlap = Counter()
        self._areas = Counter()
        self._next = None
        self._deferred = False

    def _pick(self, key, card):
        feedback = fmean(fmean(self._weights.get((dim, tag), 1.) for tag in tags)
                         if tags else 1. for dim, tags in card.features().items())
        overlap = self._overlap[key] if self.strategy != Strategy.ACTIVE else 0.
        priority = card.score * feedback / (1 + overlap)
        # Report style coverage independently of the ranking.
        return Pick(key, priority, feedback, overlap, self._areas[card.area])

    def next_card(self, *, alternative=None):
        """Yield to another domain only when it has a higher comparable priority."""
        if alternative is not None and (not isfinite(alternative) or alternative < 0):
            raise ValueError("Invalid competing priority")
        if self._next is None and self.remaining:
            self._next = min((self._pick(k, c) for k, c in self.remaining.items()),
                             key=lambda p: (-p.priority, p.id))
        self._deferred = bool(self._next and alternative is not None and self._next.priority < alternative)
        if self._deferred:
            return None  # Defer, without consuming or labeling the card.
        return self._next

    def swipe(self, key, response):
        if self._deferred or not self._next or key != self._next.id or response not in ("yes", "no", "neutral"):
            raise ValueError("Expected a valid answer to the current question")
        card = self.remaining.pop(key)
        self._next = None
        for dim, tags in card.features().items():
            for tag in tags:
                cell = (dim, tag)
                counts = self._counts[cell]
                counts[response] += 1
                prior = card_learning.scope_prior(counts)
                # Normalize the two cold-start priors of 1/2 to a multiplier of one.
                self._weights[cell] = 4 * prior["interest"] * prior["non_neutral"]
        if response == "yes":
            if card.area:
                self._areas[card.area] += 1
            if self.strategy != Strategy.ACTIVE:
                for k, other in self.remaining.items():
                    self._overlap[k] = max(self._overlap[k], _overlap(card, other))


def replay(cards, strategy, reveal, *, limit, alternative=None):
    session = Session(cards, strategy)
    trace = []
    for _ in range(limit):
        pick = session.next_card(alternative=alternative)
        if pick is None:
            break
        answer = reveal(pick.id)
        session.swipe(pick.id, answer)
        trace.append(dict(vars(pick), response=answer, areas=len(session._areas)))
    return trace
