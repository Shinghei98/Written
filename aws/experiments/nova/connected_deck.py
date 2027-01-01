"""Per-connection Sol decks. No bundled question text or fallback decision trees."""
from copy import deepcopy
from dataclasses import dataclass

import anchor_observations
import anchor_reader
import dynamic_review
from progressive_review import Background, PERSONALITY
import prepare_internal_recall as prep
import sol_anchors as core
from portfolio_review import check, digest
from sol_grant import SolGrant, PRIVATE, FITNESS
from source_deck import SourceDeck

_RESTRICTED = prep.CALENDARS | set(anchor_observations.ACTIONS)


def _policy(one_call, comparative):
    from comparative_selection import Revision
    check(type(one_call) is bool and (type(comparative) is bool or
          comparative in (Revision.DISCOVERY_INITIAL, Revision.DISCOVERY, Revision.ADAPTIVE,
                          Revision.ADAPTIVE_EXAMPLES, Revision.DECK_FIRST, Revision.CONSOLIDATED,
                          Revision.BREADTH, Revision.PIVOTAL, Revision.HYBRID))
          and (one_call or not comparative))


def revision(source, owner, data):
    """Bind a grant to the complete input, including item order and revisions."""
    return digest(["source-deck-v2", source, owner, data])


def fields_for(source, *, calendar_terms=False, city=False):
    fields = {"answers"}
    if source in prep.CALENDARS:
        fields.update(("calendar_actions", "event_groups"))
        if calendar_terms:
            fields.add("screened_terms")
    elif source == "location":
        fields.add("area_level")
        if city:
            fields.add("city")
    elif source == "health":
        fields.update(("workouts", "daily_steps", "hourly_steps"))
    else:
        raise ValueError("Unexpected source")
    return frozenset(fields)


def _calendar(data, source, include_terms):
    # Input is the host's already approved, screened calendar projection.
    # Never accept raw titles, attendees, timestamps, opaque action strings or joins.
    cards = []
    seen = set()
    for row in data:
        check(set(row) == {"id", "source", "action", "date", "event", "context"})
        check(row["source"] == source)
        core._check_card(row)
        rid, event = row["id"], row["event"]
        check(type(rid) is str and rid.strip() and rid not in seen)
        check(event is None or type(event) is str and event and event.strip() == event)
        seen.add(rid)
        cards.append(dict(row, context=row["context"] if include_terms else row["action"]))
    return cards


def _missing(*_):
    raise ValueError("No provider configured")


class ConnectedDeck(SourceDeck):
    """Prepare the complete interview from the current user's observation ledger.

    All supported calendars and private typed sources require their own matching
    grant. A source grant cannot carry over to the combined interview. Reader
    injection is only for the existing ordinary screened-source integration.
    """
    def __init__(self, source, reader=None, *, owner=None, authorize, grant=None,
                 transport="api", reserve=None, usage=None, calendar_terms=False,
                 approved_city=None, saved_project=False, max_output_tokens=16000,
                 background=None, one_call=False, comparative=False, **options):
        _policy(one_call, comparative)
        self._one_call = one_call
        self._comparative = comparative
        self._source = core._group(source)
        self._scope = source in _RESTRICTED
        self._owner = owner
        check(background is None or (type(background) is Background and source != "health"))
        check(not options.get("previous"), "Earlier connections require authorized Background")
        self._background = background
        self._grant = grant
        self._transport = transport
        check(type(saved_project) is bool and
              (not saved_project or (transport == "api" and self._scope)))
        self._saved_project = saved_project
        self._max_output_tokens = max_output_tokens
        self._reserve = reserve
        self._usage = usage
        self._calendar_terms = calendar_terms
        self._city = approved_city
        self._revision = None
        check(callable(authorize) and type(calendar_terms) is bool)
        check((not calendar_terms or source in prep.CALENDARS)
              and (approved_city is None or source == "location"))
        if self._scope:
            check(reader is None, "Use a grant-bound transport")
            self._fields = fields_for(source, calendar_terms=calendar_terms,
                                      city=approved_city is not None)
            reader = self._submit
        else:
            check(grant is None)
        def valid():
            return (authorize() is True and
                    (background is None or background.permits(owner, self._source)) and
                    (not self._scope or self._revision is None or self._permitted()))
        super().__init__(reader or _missing, authorize=valid, **options)

    def _permitted(self):
        return type(self._grant) is SolGrant and self._grant.permits(
            owner=self._owner, source=self._source, revision=self._revision,
            purpose=FITNESS if self._source == "health" else PRIVATE,
            transport=self._transport, fields=self._fields)

    def _submit(self, prompt, schema):
        def reserve(**details):
            return (self._eligible() and callable(self._reserve)
                    and self._reserve(**details) is True and self._eligible())

        check(self._revision and self._eligible())
        try:
            result, usage = anchor_reader.call(prompt, schema, model=core.SOL,
                                               transport=self._transport, reserve=reserve,
                                               saved_project=self._saved_project,
                                               max_output_tokens=self._max_output_tokens)
        except anchor_reader.ReaderError as exc:
            if str(exc) == "missing-profile-key":
                with self._lock:
                    if self._eligible() and self._phase == "preparing":
                        self._stop("unavailable")
            raise
        if self._usage:
            self._usage(dict(usage))
        check(self._eligible())
        return result

    def _prepare_tree(self, data):
        source = self._source
        if self._scope:
            snapshot = deepcopy(data)
            with self._lock:
                self._revision = revision(source, self._owner, snapshot)
                if not self._permitted():
                    self._stop("withheld")
                    raise PermissionError("Source review unavailable")
            if source in prep.CALENDARS:
                cards = _calendar(snapshot, source, self._calendar_terms)
            else:
                cards = anchor_observations.project(source, self._owner, snapshot,
                                                     approved_city=self._city)
        else:
            cards = deepcopy(list(data))
        if not cards:
            with self._lock:
                if self._eligible():
                    self._stop("no_evidence")
            raise ValueError("No observations")
        check(all(core._group(r["source"]) == source for r in cards))
        def opener(rows, read):
            if self._one_call:
                return dynamic_review.open_review(rows, read, scoped=self._scope, owner=self._owner,
                                                  comparative=self._comparative,
                                                  background=self._background, local_guard=self._eligible)
            return dynamic_review.open_review(rows, read, scoped=self._scope,
                                               owner=self._owner, background=self._background)
        return super()._prepare_tree(cards, opener=opener)


class ConnectionHistory:
    """One owner's ordered interview. Serialize host transitions.

    The host checks the current import separately from permission to use the
    exact history for the destination. Completed votes, never speculative
    siblings, enter the next connection. A replaced prefix invalidates its suffix.
    """
    def __init__(self, owner, *, authorize_history, one_call=False, comparative=False):
        check(callable(authorize_history))
        _policy(one_call, comparative)
        self._one_call = one_call
        self._comparative = comparative
        self._owner = owner
        self._authorize = authorize_history
        self._completed = {}
        self._active = None
        self._generation = 0

    def _context(self, destination, personality=None):
        generation = self._generation
        def current(owner, target, revision):
            return (self._generation == generation and
                    self._authorize(owner, target, revision) is True and
                    self._generation == generation)
        return Background(self._completed.values(), owner=self._owner, destination=destination,
                          typed=getattr(self._comparative,"value",None) in ("pivotal-v1","hybrid-v1"),
                          personality=personality, authorize=current)

    def invalidate_from(self, source):
        """On replacement or withdrawal, discard every review that depended on it."""
        source = core._group(source)
        self._generation += 1
        if self._active is not None:
            self._active.close()
            self._active = None
        if source in self._completed:
            order = list(self._completed)
            for key in order[order.index(source):]:
                del self._completed[key]

    def begin(self, source, reader=None, *, authorize, **options):
        key = core._group(source)
        check(self._active is None and key not in self._completed
              and key not in core.prep.PERSONALITY_PROVIDERS)
        self._generation += 1
        background = None if key == "health" else self._context(key)
        self._active = ConnectedDeck(source, reader, owner=self._owner, authorize=authorize,
                                     comparative=self._comparative,
                                     background=background, one_call=self._one_call, **options)
        return self._active

    def finish(self, deck):
        check(deck is self._active and deck is not None)
        settled = deck.handoff()
        check(deck is self._active and deck._eligible())
        if deck._source != "health":
            self._completed[deck._source] = settled
        self._active = None
        deck.close()
        return settled

    def personality(self, cards, reader, *, limit=8):
        check(self._active is None)
        self._generation += 1
        cards = deepcopy(list(cards))
        return self._context(PERSONALITY, cards).combined(cards, reader, limit=limit,
                                                          comparative=self._comparative,
                                                          one_call=self._one_call)


@dataclass(frozen=True)
class Handoffs:
    approved: tuple
    source_only: tuple


def partition_handoffs(interviews):
    """Separate restricted testimony before any further permissions are evaluated."""
    groups, approved, scoped = set(), [], []
    for interview in interviews:
        check(type(interview) is core.Interview)
        state = interview._state
        check(not state.global_phase and not state.queue)
        source, = {core._group(c["source"]) for c in state.cards}
        check(source not in groups)
        groups.add(source)
        if state.local_only or state.source_only:
            check(all(c["relation"] == "context" for c in state.claims))
            scoped.append(interview)
        else:
            check(source not in _RESTRICTED)
            approved.append(interview)
    return Handoffs(tuple(approved), tuple(scoped))
