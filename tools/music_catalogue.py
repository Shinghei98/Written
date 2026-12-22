"""Deterministic grouping of credited recordings for post-investigation ranking."""
from collections import defaultdict

from music_works import split_credits
from written_ontology import public_names, sol_recall as recall, sol_questions as sq
from written_ontology.sol_standalone import inactive

SOURCES = {"apple_music", "music_library"}
_RECORDING_IDS = ("isrc", "catalog_id")
_TRACK = {"Library track", "Playlist item", "Recently played", "Explicit like", "Rating",
          "Playlist addition", "Saved track"}
_FIELDS = {"album", "composer", "genre", "genres", "released", "added", "date_added",
           "last_played", "plays", "skips", "value", "resource_type"}


def metadata(card):
    """Read the stable Apple projection. Never treat a playlist curator as an act."""
    if card["source"] not in SOURCES:
        raise ValueError("Nonmusic observation in music catalogue")
    fields = card.get("music")
    structured = fields is not None
    if structured:
        # The display line can collapse equal fields or contain a literal separator.
        parts = [fields["title"], fields["artist"]]
    else:
        # Read archived packets in their original format.
        parts, fields = [], {}
        for part in recall.raw_context(card).split(" · "):
            k, sep, v = part.partition("=")
            if sep and k in _FIELDS:
                fields[k] = v.strip()
            elif not fields:
                parts.append(part.strip())
    kind = card["action"]
    resource = fields.get("resource_type", "").removeprefix("library-")
    if not parts or not parts[0] or resource in {"playlists", "stations", "music-videos"}:
        return None
    if kind == "Library artist":
        return ("artist", "", parts[0], "", "", "")
    if resource == "artists":
        return None
    if kind == "Library album" or (resource == "albums" and kind in
                                   {"Recently added", "Recently played", "Heavy rotation"}):
        unit = "album"
    elif kind in _TRACK or kind in {"Recently added", "Heavy rotation"} and resource == "songs":
        unit = "track"
    else:
        return None
    if not 2 <= len(parts) <= 3 or (kind == "Rating" and fields.get("value") != "-1"):
        return None
    title, artist = parts[:2]
    album = fields.get("album", "")
    if len(parts) == 3 and album and parts[2].startswith(album + ";"):
        # The provider detail can contain the rest of a semicolon-delimited album.
        album = parts[2]
    if not structured and (not artist or (kind in {"Explicit like", "Rating"} and
                                          artist.casefold() in {"liked", "disliked"})):
        return None
    if len(parts) == 3 and parts[2] != album and kind not in {"Explicit like", "Rating"}:
        return None
    composer = fields.get("composer", "")
    genre = fields.get("genre") or fields.get("genres", "")
    if card.get("mirror"):
        mirror = metadata(card["mirror"])
        if mirror and mirror[:3] == (unit, title, artist):
            composer, album, genre = composer or mirror[3], album or mirror[4], genre or mirror[5]
    return unit, title, artist, composer, album, genre


def _recording_ids(card):
    mirror = card.get("mirror") or {}
    return tuple(card.get(k) or mirror.get(k, "") for k in _RECORDING_IDS)


def _groups(cards):
    # Link a rating without an album only when there is a single edition.
    entries = [metadata(c) for c in cards]
    editions = defaultdict(set)
    for m in entries:
        if m and m[4]:
            editions[m[:3]].add(m[4])
    groups = defaultdict(list)
    for n, m in enumerate(entries, 1):
        if not m:
            continue
        choices = editions[m[:3]]
        album = m[4] or (next(iter(choices)) if len(choices) == 1 else "")
        groups[(m[2], m[0], m[1], album)].append((n, m))
    # Matching printed titles can still describe different recordings. Split
    # only on explicit conflicts. Never arbitrarily assign a missing ID.
    result = []
    for info, rows in sorted(groups.items()):
        by_identity = defaultdict(list)
        def record(n):
            return _recording_ids(cards[n-1])
        conflicts = [k for k in range(len(_RECORDING_IDS)) if len({record(n)[k] for n,_ in rows} - {""}) > 1]
        for n, m in rows:
            # With no performer, a different composer can be the only way
            # to distinguish two songs with the same printed title.
            writer = "" if m[2] else m[3]
            by_identity[writer, tuple(record(n)[k] for k in conflicts)].append((n, m))
        result.extend((info, bucket) for bucket in by_identity.values())
    return result


def catalogue(cards):
    credits, items, members = {}, [], []
    def credit(role, value):
        return credits.setdefault((role, value), len(credits)+1) if value else 0
    for (artist, kind, title, album), entries in _groups(cards):
        def common(i):
            values = {m[i] for _, m in entries if m[i]}
            return next(iter(values)) if len(values) == 1 else ""
        items.append([kind, title, credit("p", artist), credit("c", common(3)), album, common(5)])
        members.append([n for n, _ in entries])
    return dict(credits=[list(k) for k in credits], items=items), members


def credited(credit, name, original):
    return any(sq._mentions(sq._norm(s), credit) for s in (name, original) if s.strip())


def composer_witnesses(cards):
    """A missing composer may be verified by a typed credit on the same recording."""
    tracks = [c for c in cards if c["source"] in SOURCES and c.get("music", {}).get("title")
              and "artist" in c["music"] and any(_recording_ids(c))
              and not any(inactive(r) or r.get("hidden") for r in (c, c.get("mirror") or {}))]
    witnesses = {}
    for (_, kind, _, _), rows in _groups(tracks):
        if kind != "track" or len(rows) < 2:
            continue
        # The existing catalogue separates conflicting editions. Require a shared
        # provider ID as well, and retain the exact row that supplied the credit.
        credits = set()
        sources = {}
        missing = {}
        for n, _ in rows:
            card = tracks[n-1]
            ids = [(k, v) for k, v in enumerate(_recording_ids(card)) if v]
            composer_fields = [r["music"]["composer"] for r in (card, card.get("mirror") or {})
                               if r.get("music", {}).get("composer")]
            if not composer_fields:
                missing[card["id"]] = ids
                continue
            for credit in composer_fields:
                credits.add(frozenset(public_names.key(s) for s in split_credits(credit)))
            for key in ids:
                sources.setdefault(key, card["id"])
        if len(credits) == 1:
            names = credits.pop()
            for action_id, ids in missing.items():
                witness = next((sources[k] for k in ids if k in sources), None)
                if witness:
                    witnesses[action_id] = (names, witness)
    return witnesses


def identity_keys(cards):
    """Exact musician spellings in credit fields across the permitted inventory."""
    keys = set()
    for card in cards:
        if fields := card.get("music"):
            credits = [fields.get(field, "") for field in ("artist", "composer")]
            if card["action"] == "Library artist":
                credits.append(fields.get("title", ""))
            if mirror := card.get("mirror"):
                keys.update(identity_keys((mirror,)))
        elif card["source"] in SOURCES and (record := metadata(card)):
            credits = record[2:4]
        else:
            continue
        for credit in filter(None, credits):
            for spelling in [credit, *split_credits(credit)]:
                keys.add(public_names.key(spelling))
    return keys
