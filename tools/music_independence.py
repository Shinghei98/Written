"""Shared release identities and offline independence comparisons."""

from collections import defaultdict
from random import Random

import music_catalogue as music
from written_ontology.v1 import diagnosticity, scoring


def release_keys(records):
    """Group known releases in one owner's snapshot, after track-level interpretation.

    Use the catalogue's edition resolution. Track credits can vary on a single
    release. Ambiguous album identities and unassigned events stay as they were.
    Never join distinct releases through a shared recording.
    """
    records = [r for r in records if r["source"] in music.SOURCES]
    albums = defaultdict(set)
    links = defaultdict(set)
    for (artist, kind, title, album), entries in music._groups(records):
        if kind == "album":
            album = title
        if not album:
            continue
        name = " ".join(album.casefold().split())
        credit = " ".join(artist.casefold().split())
        for pos, _ in entries:
            record = records[pos - 1]
            event = diagnosticity.decision_id(record)
            if not event:
                continue
            if kind == "album":
                albums[name].add(credit)
            links[event].add((name, credit))

    keys = {}
    for event, editions in links.items():
        candidates = set()
        for name, credit in editions:
            owners = albums[name]
            # A single identified release unites different track credits.
            # With no album row or conflicting editions, require matching credits.
            artist = next(iter(owners)) if len(owners) == 1 else credit
            if not artist or len(owners) > 1 and artist not in owners:
                break
            candidates.add((name, artist))
        else:
            if len(candidates) == 1:
                keys[event] = next(iter(candidates))
    return keys


def rescore(base, votes, weights, keys):
    """Isolate repeat support on ordinary artist and genre questions.

    Hold the graph-5 peak action term fixed. Otherwise an undated summary
    can replace a set of event winners and increase importance after pooling.
    Never change the graph or the receipt shown to the reviewer.
    """
    if not votes or base["claim"]["relationship"] != "interest":
        raise ValueError("Expected a scored music interest")
    peak = max(v["strength"] for v in base["contributions"])
    def importance(support):
        return round(.55 * support + 45 * peak, 4)
    if scoring.POLICY != "written-graph-5" or importance(base["support"]) != base["importance"]:
        raise ValueError("Unexpected baseline importance formula or score type")
    pooled = [dict(v, event=keys.get(v["event"], v["event"]))
              if v["source"] in music.SOURCES else v for v in votes]
    trial = scoring._aggregate(pooled, weights)
    return dict(trial, importance=importance(trial["support"]))


def draft(baseline, revised, *, seed, size=25, explore=10):
    """Blind, balanced draft from two frozen rankings of unique concept IDs.

    Each pair of picks starts with a coin flip. Both exact top-k sets get
    labels, including the shared picks. The extra draw is uniform over the
    remainder. Assigned slots are for acquisition only, never the primary metric.
    """
    if (not seed or size < 1 or explore < 0 or len(baseline) < size * 2 + explore
            or len(set(baseline)) != len(baseline) or len(baseline) != len(revised)
            or set(baseline) != set(revised)):
        raise ValueError("Need identical, unique candidate pools with enough unseen concepts")
    rng = Random(seed)
    orders = {"baseline": iter(baseline), "revised": iter(revised)}
    picks = {}
    for _ in range(size):
        for arm in rng.sample(list(orders), 2):
            key = next(k for k in orders[arm] if k not in picks)
            picks[key] = arm
    for key in rng.sample(sorted(set(baseline) - picks.keys()), explore):
        picks[key] = "explore"
    order = list(picks)
    rng.shuffle(order)
    return [(key, picks[key]) for key in order]
