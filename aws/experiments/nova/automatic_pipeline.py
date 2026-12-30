"""Reusable automatic interview, with offline replay through the same reader."""
from dataclasses import dataclass
from copy import deepcopy

import automatic_evidence as evidence
import automatic_interview as source_review
import automatic_synthesis as synthesis
import staged_interview as st
from portfolio_review import check, digest, encode


def begin_connection(portfolio, reader, *, public, measurements=(), weeks=None, adaptive=False):
    """Claim-first path for a single authorized import. Returns a live local session."""
    from claim_interview import connect as begin
    return begin(portfolio, reader, public=public, measurements=measurements, weeks=weeks, adaptive=adaptive)


def after_personality(sessions, reader, *, public, scope, guard, personality_complete, terms=(), adaptive=False):
    """Use actual source testimony in the claim-first path."""
    from claim_interview import after_personality as combine
    return combine(sessions, reader, public=public, scope=scope, guard=guard,
                   personality_complete=personality_complete, terms=terms, adaptive=adaptive)


def retail_vocabulary(reader, i):
    """Public, account-independent request. This is never seeded with inventory terms."""
    import nova_provider
    prompt="\n".join(["Build a general English public goods dictionary. No customer data is provided.",
        encode(dict(public_catalog=evidence.CATALOG[i])),
        'List up to 230 different common single English nouns that indicate specific hobby equipment, craft materials, supplies or domains in this category. Use lowercase base forms. No brands, personal care, health, sensitive or identifying vocabulary. Only return JSON like {"words":"space separated nouns"}.'])
    body=nova_provider._body("anchors",prompt,(),(),1000)
    for attempt in range(2):
        reply=reader(body)
        try:
            words=evidence.public_terms(nova_provider._json_reply(nova_provider._text(reply)).get("words"))
            if words:
                return words
        except (ValueError, AttributeError, KeyError, TypeError):
            pass
        body=nova_provider._body("anchors",prompt.replace("230","95")+" No repetition.",(),(),700)
    return set()


@dataclass(frozen=True)
class Review:
    portfolio: object
    proposals: dict
    motifs: list
    counts: dict
    seal: str

    def session(self):
        """Another fresh session for a branch test, never another model call."""
        self.portfolio.current()
        check(self.seal == digest([self.portfolio.binding,self.proposals,self.motifs,self.counts]))
        return st.Connection(self.portfolio, editorial=self.proposals)


def connect(portfolio, reader):
    check(portfolio.scope.sources <= st.prep.SUPPORTED | st.prep.PERSONALITY_PROVIDERS)
    raw, motifs, counts = source_review.generate(portfolio, reader)
    seal = digest([portfolio.binding, raw, motifs, counts])
    return Review(portfolio, raw, motifs, counts, seal)


def complete(reviews, terms, reader, *, scope, guard, personality_complete, audit=None, only=None, public=None,
             typed=False):
    """Create unasserted possibilities. The caller applies gates to actual answers at offer time."""
    check(guard() is True and personality_complete is True and scope.mode == "global")
    check(only is None or only in synthesis.DISCOVERY)
    check(not typed or bool(public))
    if public is not None:
        check(isinstance(terms,(list,tuple)) and bool(public) and
              all(isinstance(t,str) and t in public for t in terms))
    check(scope.sources <= st.prep.SUPPORTED | st.prep.PERSONALITY_PROVIDERS)
    reviews = list(reviews)
    names = [st._connection_name(review.portfolio) for review in reviews]
    check(len(set(names))==len(names))
    by_name = dict(zip(names,reviews))
    check({s for review in reviews for s in review.portfolio.scope.sources} == scope.sources)
    check(sum(len(r.portfolio.scope.sources) for r in reviews)==len(scope.sources))
    if evidence.MUSIC <= scope.sources:
        check(any(r.portfolio.scope.sources == evidence.MUSIC for r in reviews))
    check(not scope.sources & evidence.LOCAL and
          all(review.portfolio.scope.owner == scope.owner for review in reviews))
    providers = scope.sources & st.prep.PERSONALITY_PROVIDERS
    check(len(providers)==1)
    for review in reviews:
        review.session()
    p = by_name[next(iter(providers))].portfolio

    def authorized(body):
        check(guard() is True)
        reply = reader(body)
        check(guard() is True)
        return reply

    hints = source_review.indirect(p, authorized, terms) if only in (None, "extensions") else []
    settings = None
    if typed:
        from public_interview import setting
        settings = {name:setting(review.portfolio) for name,review in by_name.items()}
    return synthesis.generate({name:rev.session for name, rev in by_name.items()},
            {name:deepcopy(rev.motifs) for name, rev in by_name.items()}, hints, authorized,
            scope=scope, guard=guard, personality_complete=personality_complete, audit=audit, only=only,
            public=public, restrict_discovery=public is not None, settings=settings)


# Broad public domains independent of any user, source provider, or trial.
# The response may omit valuable words. Never complete it from private examples.
PUBLIC_DOMAINS = (
    "non-sensitive recreation, activities and participatory events",
    "educational activities, collaboration and public events, excluding institutions",
    "music genres, instruments, dance styles and performance",
    "creative work, books, games, arts and entertainment genres",
    "sport, leisure, nature and travel activities",
    "crafts, collecting, technology and hobbies",
    "everyday practical skills, learning and creative projects",
    "food, cooking, ordinary household projects and gardening",
)


def vocabulary(reader,i):
    import nova_provider
    prompt = "\n".join(["Make a public dictionary for a general audience. No user data is supplied.",
            encode(dict(domain=PUBLIC_DOMAINS[i])),
            'Give exactly 120 distinct English common nouns or verbs for specific subjects in this field. '
            'No people, organizations, places, professions, politics, private, sensitive, faith, medical or identity terms. '
            'Lowercase only. No repetition. One JSON object {"words":"space separated words"}.'])
    for n in (120,65):
        response = reader(nova_provider._body("anchors",prompt.replace("120", str(n)),(),(),650))
        try:
            words = evidence.public_terms(nova_provider._json_reply(nova_provider._text(response)).get("words"))
            if words:
                return words
        except (ValueError, AttributeError, KeyError, TypeError):
            pass
    return set()


def closed_terms(text, vocabulary):
    """A public subject bag drops all unrecognized fields and word order."""
    return " ".join(sorted({t for t in text.split() if t in vocabulary}))



def project_inventory(records, vocab, public, retail, fields):
    """Process one complete inventory, including cancellations and hidden duplicates.

    fields(row) retrieves the authorized title, bio or generic local Vision labels
    from the matching raw record. It supplies no proposed interpretations. The host
    verifies the original archive and identity bindings before calling this method.
    """
    from written_ontology.v1 import diagnosticity
    records = list(records)
    sources = {r["source"] for r in records}
    check(len(sources) <= 1 or sources == evidence.MUSIC)
    check(sources <= st.prep.SUPPORTED | st.prep.PERSONALITY_PROVIDERS)
    if sources & evidence.LOCAL:
        return [], []
    if sources & st.prep.PERSONALITY_PROVIDERS:
        return [], sorted({t for r in records for t in vocab.indirect(r["context"])} & set(public))[:90]
    has_images = any(r.get("photo") for r in records)
    components = evidence.components(records)
    def group(r):
        return components[r["source"], r["id"]]
    vetoes = {group(r) for r in records if diagnosticity.cancelled(r["action"])} - {None}
    retained = []
    for row in records:
        s = row["source"]
        if (s=="photos" and not row.get("photo") and has_images
                or diagnosticity.cancelled(row["action"]) or group(row) in vetoes):
            continue
        details = fields(row)
        if s=="twitter" and row["action"]=="following":
            check(isinstance(details.get("bio"),str))
        if s in st.prep.CALENDARS:
            check(isinstance(details.get("title"),str))
        words = vocab.project(row, **details)
        if s in st.prep.RETAIL:
            words = evidence.merchandise(words,retail)
        elif s in st.prep.CALENDARS and row["action"] in ("Scheduled flight leg","Scheduled flight journey"):
            # Fixed action category already replaces the whole title.
            pass
        elif s not in evidence.MUSIC | {"photos","duolingo"}:
            words = closed_terms(words,public)
        if s=="steam" and "never played" in row["context"].casefold():
            continue
        if words:
            retained.append(evidence.entry(row,words,groups=components))
    return retained, []
