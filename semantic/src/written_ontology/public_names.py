"""English-first public names. Only explicit translations establish aliases."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re
import unicodedata


GUIDANCE = """For each public proper name, resolve the established English name
or reliable romanization AND the official original-language spelling, even for
Latin-script credits, stage names, acronyms, groups and franchises. Use the
original public name in its native script, never a legal name behind a stage
name. An English-only source does not establish that both names are identical.
Preserve diacritics. Use separate English and original fields. Repeat the
English spelling in original only if both public names are genuinely identical.
An empty original means unknown. Never guess or invent a transliteration."""


def key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def non_latin(text):
    return any(c.isalpha() and "LATIN" not in unicodedata.name(c, "") for c in text)


@dataclass(frozen=True)
class Name:
    english: str
    original: str

    @property
    def display(self):
        return f"{self.english} ({self.original})"

    def variants(self):
        return self.english, self.original, self.display, f"{self.original} ({self.english})"

    def wire(self):
        return dict(english=self.english, original=self.original)


def pair(value):
    """Recognize older mixed-script pairs in either order. Two Latin strings
    need a structured translation. Never strip a year, edition or ordinary qualifier."""
    if isinstance(value, dict):
        if set(value) != {"english","original"}:
            raise ValueError("Invalid public name")
        a, b = value["english"], value["original"]
        if not all(isinstance(t,str) and t.strip() == t and t.isprintable()
                   and any(c.isalpha() for c in t) for t in ((a,b) if b != "" else (a,))) or non_latin(a):
            raise ValueError("Invalid public name")
        return Name(a,b) if b and key(a) != key(b) else None
    match = re.fullmatch(r"([^()（）]+?)\s*[（(]([^()（）]+)[)）]", value.strip())
    if not match:
        return None
    a, b = (t.strip() for t in match.groups())
    if not all(any(c.isalpha() for c in t) for t in (a,b)) or non_latin(a) == non_latin(b):
        return None
    return Name(b,a) if non_latin(a) else Name(a,b)


def display(value):
    name = pair(value)
    if name:
        return name.display
    return value["english"] if isinstance(value,dict) else value


class Catalogue:
    """Only public canonical names. No user assertions, popularity or prior answers."""
    @classmethod
    def published(cls, rows, *, identities=()):
        """Use only the canonical label and a compatible published entity type."""
        def names():
            for family, concept, english, original, preferred, category in rows:
                if not preferred or not english or key(english) != key(preferred):
                    continue
                # The published type covers all work/media families. Only
                # "creator" needs the dictionary to distinguish group vs person.
                kind = family if category == "creator" and family in {"person", "group"} else category
                if kind in {"person", "group", "organization", "place", "event", "work"}:
                    # The historical dictionary also used original_label for
                    # short forms. Only trust cross-script pairs from it.
                    yield kind, concept, english, original if non_latin(original or "") else ""
        catalogue = cls(names())
        for kind, concept, music, labels in identities:
            catalogue.music_roles[concept] = music
            # Older creator records do not distinguish a person from a group.
            kinds = ("person", "group") if kind == "creator" else (kind,)
            for label in labels:
                for target in kinds:
                    catalogue.identity_labels[target, key(label)].add(concept)
        return catalogue

    def __init__(self, rows):
        self.entries = defaultdict(dict)
        self.identity_labels = defaultdict(set)
        self.music_roles = {}
        for kind, concept, english, original in rows:
            try:
                name = pair(dict(english=english, original=original or ""))
            except ValueError:
                continue
            # A historical copy of the English field is not proof that no
            # other spelling exists. It can still disambiguate an ID collision.
            for label in name.variants() if name else (english,):
                self.entries[kind, key(label)][concept, name] = name

    def music_identity(self, kind, value):
        """True/False for a classified identity, None if unknown, 'ambiguous' on conflicts."""
        if kind not in {"person", "group"}:
            return None
        name = pair(value)
        labels = name.variants() if name else (display(value),)
        matches = set()
        other_kind = "group" if kind == "person" else "person"
        opposite = False
        for label in labels:
            spelling = key(label)
            matches.update(self.identity_labels.get((kind, spelling), ()))
            # A dictionary translation can contribute names the graph spells differently.
            for concept, _ in self.entries.get((kind, spelling), {}):
                matches.add(concept)
            opposite = opposite or (other_kind, spelling) in self.identity_labels or (other_kind, spelling) in self.entries
        if len(matches) == 1:
            return self.music_roles.get(next(iter(matches)))
        return "ambiguous" if matches or opposite else None


class Index:
    """Reconcile typed names from the current inventory with public identities."""
    def __init__(self, catalogue=None):
        self.names = defaultdict(dict)
        self.catalogue = catalogue
        self.same = set()
        self.conflicts = set()
        self.published = {}
        self.sources = {}

    def observe(self, kind, value, source=None):
        # Unstructured text can match an alias, never establish a translation.
        proposed = pair(value) if isinstance(value,dict) else None
        label = display(value) if isinstance(value,dict) else value
        if isinstance(value, dict) and key(value["english"]) == key(value["original"]):
            self.same.add((kind,key(label)))
        self.add(kind, proposed)
        if source and isinstance(value,dict):
            self.sources.setdefault((kind, proposed or key(label)), source)
        if self.catalogue is None:
            return
        for spelling in proposed.variants() if proposed else (label,):
            matches = self.catalogue.entries.get((kind,key(spelling)), {})
            if len(matches) > 1:
                self.conflicts.add((kind,key(spelling)))
            elif matches:
                concept, name = next(iter(matches))
                if name:
                    for alias in name.variants():
                        if len(self.catalogue.entries[kind,key(alias)]) > 1:
                            self.conflicts.add((kind,key(alias)))
                    self.published[kind,name] = concept
                    self.add(kind,name)

    def identity(self, kind, label):
        """A bare Latin credit alone is neither a translation nor a confirmed mononym."""
        if self.ambiguous(kind, label):
            return None, "conflict"
        name = self.resolve(kind, label)
        if name:
            return name, "catalogue" if (kind,name) in self.published else "bilingual"
        if (kind,key(label)) in self.same and not non_latin(label):
            return None, "identical"
        return None, "unresolved"

    def add(self, kind, name):
        if name:
            for label in name.variants():
                self.names[kind, key(label)][key(name.display)] = name

    def resolve(self, kind, label):
        candidates = self.names.get((kind,key(label)),{})
        if len(candidates) == 1:
            name, = candidates.values()
            if all((kind,key(s)) not in self.conflicts and len(self.names[kind,key(s)]) == 1
                   for s in name.variants()):
                return name
        return None

    def ambiguous(self, kind, label):
        return ((kind,key(label)) in self.conflicts or
                bool(self.names.get((kind,key(label)))) and not self.resolve(kind,label))
