"""Bounded navigation over the projected investigation. No claim extraction."""
from collections import defaultdict
from itertools import groupby
import json
import re
from unicodedata import normalize


GUIDE = """evidence_index is optional navigation, never evidence or a priority list.
actions=[example row, row count, distinct known events, rows lacking event]
per source/action. events groups rows of ONE event. literal=[fields, rows]
links equal values per field or whole text segments. overlap links shared wording
only. Row ranges are inclusive. Matching text cannot prove identity, credit,
affiliation or independent events. Verify each original row and survey unindexed
rows too. The index can omit groups to save space."""


_NAMES = {"title", "artist", "album", "composer", "genre"}
_WORDS = re.compile(r"[^\W_]+")


def _rows(records):
    """Unpack only the visible columns of observation_rows.compact_music."""
    for n, source, action, _, context, event in records["evidence"]:
        yield n, source, action, context, event
    music = records.get("music", {})
    for table in music.get("tables", ()):
        for row in table["rows"]:
            fields = list(zip(table["columns"], row, strict=True))
            shared = {k: v for k, v in fields if isinstance(k, str)}
            for header, values in fields:
                if isinstance(header, dict):
                    facts = dict(shared, **dict(zip(header["fields"], values, strict=True)))
                    yield facts.pop("id"), header["source"], header["action"], facts, shared["event"]


def _labels(context, names, field="text"):
    if isinstance(context, dict):
        for key, value in context.items():
            if key in _NAMES:
                if type(value) is int:
                    value = names[str(value)][0]
                yield from _labels(value, names, key)
            elif key in ("same_entry", "metadata", "ocr", "observation"):
                yield from _labels(value, names, "text")
            elif key not in ("id", "source", "event", "date", "added", "date_added",
                              "last_played", "released", "created", "time_zone", "kind",
                              "resource_type"):
                yield from _labels(value, names, ("field", key))
    elif isinstance(context, list):
        for item in context:
            yield from _labels(item, names, field)
    elif isinstance(context, str):
        for piece in (context.split(" · ") if field == "text" else [context]):
            value = " ".join(normalize("NFKC", piece).casefold().split())
            if any(c.isalpha() for c in value):
                yield field, value


def _ranges(ids):
    parts = []
    for _, group in groupby(enumerate(ids), lambda pair: pair[1]-pair[0]):
        values = [n for _, n in group]
        parts.append(str(values[0]) if len(values)==1 else f"{values[0]}-{values[-1]}")
    return ",".join(parts)


def _fit(items, limit):
    """Omit an entire optional hint rather than truncate its row membership."""
    result = []
    for item in items:
        cost = len(json.dumps(item, separators=(",", ":"))) + 1
        if cost <= limit:
            result.append(item)
            limit -= cost
        if limit < 4:
            break
    return result


def index(state, records):
    """Citations always refer to the original 1-based row, never a group."""
    actions, events = defaultdict(list), defaultdict(list)
    full, phrases = defaultdict(set), defaultdict(set)
    sources, units = {}, {}
    names = records.get("music", {}).get("names", {})
    for n, source, action, facts, event in sorted(_rows(records), key=lambda r: r[0]):
        if type(n) is not int or n < 1 or n in sources:
            raise ValueError("Invalid evidence row number")
        sources[n], units[n] = source, event
        actions[source, action].append(n)
        if event is not None:
            events[event].append(n)
        for role, label in _labels(facts, names):
            full[role, label].add(n)
            phrases[label].add(n)
            words = _WORDS.findall(label)
            for word in words:
                if len(word) >= 5 and word.isalpha():
                    phrases[word].add(n)
            for left, right in zip(words, words[1:]):
                if any(ch.isalpha() for ch in left+right):
                    phrases[left, right].add(n)
    if set(sources) != set(range(1, len(state.cards)+1)):
        raise ValueError("Incomplete evidence numbering")

    def summarize(ids):
        known = {units[n] for n in ids if units[n] is not None}
        return [ids[0], len(ids), len(known), sum(units[n] is None for n in ids)]

    def order(ids):
        return (-len({sources[n] for n in ids}), -len(ids), ids)

    # A single alias, repeated field or pair of words must never create votes
    # for a group. Equivalent row sets appear only once in the lexical index.
    literal = defaultdict(set)
    for (role, _), ids in full.items():
        if len(ids)>1:
            literal[tuple(sorted(ids))].add("field" if isinstance(role,tuple) else role)
    fragments = {tuple(sorted(ids)) for ids in phrases.values() if len(ids)>1}
    fields = ([sorted(literal[ids]), _ranges(ids)] for ids in sorted(literal, key=order))
    groups = {
        "actions": _fit((summarize(ids) for ids in actions.values()), 460),
        "events": _fit((_ranges(ids) for ids in events.values() if len(ids)>1), 520),
        "literal": _fit(fields, 990),
        "overlap": _fit((_ranges(ids) for ids in sorted(fragments-literal.keys(),key=order)), 620),
    }
    return {k:v for k,v in groups.items() if v}
