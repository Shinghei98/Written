"""Deterministic recording matching and explicitly sourced offline credit corrections."""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3

from written_ontology.public_names import key
from written_ontology.sol_pipeline import _json

MEDIA = ("tv", "movie", "anime", "musical", "game")
RELATIONS = ("opening", "ending", "theme", "score", "musical_number", "licensed")


def digest(*parts):
    return sha256(_json(parts).encode()).hexdigest()


@dataclass(frozen=True)
class Identity:
    recording: str
    composition: str = ""
    apple: str = ""


def identity(item, credits, cards):
    unit, title, performer, composer, album, _ = item
    artist = key(credits[performer-1][1]) if performer else ""
    writer = key(credits[composer-1][1]) if composer else ""
    if unit == "album":
        return Identity(digest(unit, key(title), artist or writer))
    def provider(field):
        values = {r[field] for card in cards for r in (card, card.get("mirror") or {}) if r.get(field)}
        return digest(field, values.pop()) if len(values) == 1 else ""
    apple = provider("catalog_id")
    recording = provider("isrc") or apple
    # With no recording ID keep versions intact. A compilation can contain
    # the same recording. A title alone can never identify a composition.
    title = key(title)
    if not recording:
        recording = digest(unit, title, artist, writer, key(album))
    composition = ""
    if writer and writer not in {"unknown", "traditional", "various artists", "anonymous"}:
        base = re.sub(r"\s*(?:[\[(]| - )(?:live|cover)(?: version| acoustic| at [^)\]]+)?[)\]]?$", "", title)
        if base:
            composition = digest("composition", base, writer)
    return Identity(recording, composition, apple)


def _subject(w):
    if (not isinstance(w, dict) or set(w) != {"name", "original", "medium", "relation"} or
            w["medium"] not in MEDIA or w["relation"] not in RELATIONS or
            not all(isinstance(s, str) and s == s.strip() and len(s) <= 240 and s.isprintable()
                    for s in (w["name"], w["original"])) or not w["name"]):
        raise ValueError("invalid-affiliation")
    return key(w["name"]), w["medium"]


def decision(status, works=()):
    """One stored answer, possibly with more than one independently credited work."""
    if (status not in ("identified", "none_known", "uncertain") or not isinstance(works, (list, tuple))
            or (status == "identified") != bool(works)):
        raise ValueError("invalid-affiliation-status")
    seen = set()
    for w in works:
        subject = _subject(w)
        if subject in seen:
            raise ValueError("duplicate-affiliation")
        seen.add(subject)
    return dict(status=status, works=list(works))


def _reference(value):
    return isinstance(value, str) and value.startswith("https://") and bool(value[8:].strip())


def reviewed(value):
    """Accept a frozen decision or a sourced correction. Never use an old generated link."""
    if not isinstance(value, dict) or not {"status", "works"} <= value.keys():
        raise ValueError("invalid-affiliation")
    extra = value.keys() - {"status", "works"}
    if extra and (extra - {"origin", "revision", "via"} or not _reference(value.get("origin"))
                  or type(value.get("revision")) is not int or value["revision"] <= 0):
        raise ValueError("unreviewed-affiliation")
    return decision(value["status"], value["works"])


class Catalogue:
    """Offline corrections only. Older unreviewed rows stay untouched and invisible."""
    def __init__(self, root):
        self.path = Path(root) / "music-affiliations.sqlite3"

    @contextmanager
    def _db(self):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS links (
                recording TEXT PRIMARY KEY, composition TEXT, apple TEXT, answer TEXT NOT NULL,
                origin TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0)""")
            db.execute("CREATE INDEX IF NOT EXISTS compositions ON links(composition)")
            db.execute("CREATE INDEX IF NOT EXISTS apple_ids ON links(apple)")
            db.execute("CREATE INDEX IF NOT EXISTS corrections ON links(revision)")
            yield db

    @property
    def revision(self):
        if not self.path.exists():
            return 0
        with self._db() as db:
            return db.execute("SELECT COALESCE(MAX(revision),0) FROM links").fetchone()[0]

    def lookup(self, identities):
        if not self.path.exists() or not identities:
            return {}
        recordings = {i.recording for i in identities.values()}
        compositions = {i.composition for i in identities.values() if i.composition}
        apple_ids = {i.apple for i in identities.values() if i.apple}
        exact, shared, apple_matches = {}, {}, {}
        with self._db() as db:
            def marks(group):
                return ",".join("?" for _ in group) or "NULL"
            query = f"""SELECT recording,composition,apple,answer,origin,revision FROM links
                WHERE revision > 0 AND (recording IN ({marks(recordings)})
                OR composition IN ({marks(compositions)}) OR apple IN ({marks(apple_ids)}))"""
            for rec, comp, apple, raw, origin, revision in db.execute(query, [*recordings, *compositions, *apple_ids]):
                if not _reference(origin):
                    continue
                answer = decision(**json.loads(raw))
                exact[rec] = dict(**answer, origin=origin, revision=revision)
                if apple:
                    apple_matches.setdefault(apple, set()).add(rec)
                # Only explicit composition-level credits travel to another
                # performance. A licensed recording never makes its cover a tie-in.
                if comp and answer["works"] and all(w["relation"] != "licensed" for w in answer["works"]):
                    shared.setdefault(comp, {})[raw] = exact[rec]
        known = {}
        for n, identity in identities.items():
            options = shared.get(identity.composition, {})
            aliases = apple_matches.get(identity.apple, set())
            if identity.recording in exact:
                known[n] = exact[identity.recording]
            elif len(aliases) == 1 and (identity.recording == identity.apple or identity.apple in aliases):
                known[n] = exact[next(iter(aliases))]
            elif len(options) == 1:
                known[n] = dict(next(iter(options.values())), via="composition")
        return known

    def correct(self, identity, answer, *, reference):
        """Explicit factual correction only. A personal answer is never a catalogue edit."""
        if not _reference(reference):
            raise ValueError("public-source-required")
        with self._db() as db:
            db.execute("""INSERT OR REPLACE INTO links(recording,composition,apple,answer,origin,revision)
                VALUES (?,?,?,?,?,(SELECT COALESCE(MAX(revision),0)+1 FROM links))""",
                       (identity.recording, identity.composition, identity.apple, _json(decision(**answer)), reference))
