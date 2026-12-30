"""Non-generative local projection for the private automatic interview study.

Input is an authorized inventory of archived machine observations. Never reads
prior findings, labels made by reviewers, candidate leads, questions or votes.
The external reader receives a vocabulary projection, never the source text.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
import re
import unicodedata

from portfolio_review import check, digest, key, safe
from written_ontology.sol_personal import _CONTACT, _PRIVATE
from written_ontology.v1.diagnosticity import cancelled
import prepare_internal_recall as prep

LOCAL = {"health", "location"}
MUSIC = {"music_library", "apple_music"}
# Remove fields and sensitive contexts before lexical projection. Even a word
# in a public vocabulary is not authorization to send the containing sentence.
_RISK = re.compile(
    r"\b(?:patient|prescription|clinic|treatment|therap\w*|diagnos\w*|birth(?:day)?|"
    r"medicine|cancer|surgery|medication|hiv|psychiatr\w*|illness|illnesses|fertility|"
    r"pharmacy|pregnan\w*|religio\w*|politic\w*|voting|election|worship|sexual\w*|"
    r"income|salary|tax|bank|mortgage|passport|invoice|license|address|password|"
    r"private|confidential|messages?|chat|receipts?|identification|documents?|"
    r"latitude|longitude|residence|hometown|employer|school|university|campus|"
    r"medical|hospital|health|emergenc(?:y|ies)|police|surger(?:y|ies)|financ\w*|"
    r"family|families|parent|mother|father|sister|brother|daughter|son|wife|husband|"
    r"contact|relative|cousin|patient|grand\w*|injur\w*|ambulance|pregnan\w*|doctor|"
    r"passwords?|prompts?|instructions?|ignore|assistant|override)(?:e?s)?\b", re.I)
_DULL = frozenset("""left right foreground background shows showing visible front bottom top
center middle next behind beside near side below above small large several across image pictures
picture photo screenshot screen unknown user record online person people someone wearing
female male woman girl boy child human young adult face hair text view looking holding nearby
white black blue green red yellow words street city road house phone room number name location
official channel everyday example today tomorrow morning afternoon evening event date week
month year monday tuesday wednesday thursday friday saturday sunday january february march
april june july august september october november december school college account department
meeting calendar company office invitation email link other through various part series full
version set free made high low video featuring within very well about only having being current
always every different between under another each during most same never immediate question
therefore might really using general similar much asked asking response understand seem seems
sometimes probably would interesting interest likely important personal information details
including particular possible something experience activity activities liked library online
followed posted rating list added regular daily times count total duration first last hours""".split())


def _scrub(text):
    # A contact may itself contain dots and underscores. Remove it before
    # splitting sentences or separating words in a machine-generated label.
    return _CONTACT.sub(" ", unicodedata.normalize("NFKC", text)).replace("_", " ")


class Vocabulary:
    def __init__(self, words, names, stops, languages=()):
        self.base = {w for w in words if w.isascii() and w.islower() and w.isalpha()}
        self.stops = _DULL | {w.casefold() for w in (*names, *stops)}
        self.languages = {w.casefold() for w in languages
                          if re.fullmatch(r"[A-Za-z]+(?:[ -][A-Za-z]+){0,3}", w)
                          and safe(w, 60) and not _RISK.search(w)}
        self.entities = set()

    def common(self, word):
        if word in self.stops or word in self.entities or len(word) < 3 or len(word) > 22:
            return False
        if word in self.languages or word in self.base:
            return True
        for suffix in ("ies", "es", "s", "ing", "ed"):
            if word.endswith(suffix):
                stem = word[:-len(suffix)]
                if any(v in self.base and v not in self.stops and v not in self.entities for v in
                       (stem,stem+"e",stem+"y" if suffix=="ies" else stem[:-1] if stem[-2:-1]==stem[-1:] else stem)):
                    return True
        return False

    def tokens(self, text):
        text = _scrub(text)
        if _RISK.search(text) or _PRIVATE.search(text):
            return []
        return list(dict.fromkeys(t for t in re.findall(r"(?<!\w)[a-z]{3,22}(?!\w)", text.casefold())
                                  if self.common(t) and safe(t)))

    def project(self, row, *, labels=(), title=None, bio=None):
        source, action = row["source"],row["action"]
        if source not in prep.SUPPORTED or source in LOCAL or source in prep.PERSONALITY_PROVIDERS:
            return ""
        check(safe(action, 90))
        context = row['context']
        typed_genre = None
        if source in MUSIC:
            media = row.get('music') or {}
            resource = (media.get('resource_type') or '').casefold().removeprefix('library-')
            identity = (action in ("Library artist", "Library playlist")
                        or resource in ("artists", "playlists", "artist", "playlist"))
            fields = [] if identity else [media.get('title') or '', media.get('album') or '']
            # Genre is an existing categorical field. Never admit free-form
            # artist names, playlist names, composer names or usage counters.
            genre = media.get('genre') or ''
            if (re.fullmatch(r"[a-zA-Z]{1,14}(?:[- &/][a-zA-Z]{1,14}){0,2}",genre)
                    and safe(genre) and not _RISK.search(genre)
                    and all(len(w)==1 or self.common(w) for w in re.findall('[a-z]+',genre.lower()))):
                typed_genre=genre.lower()
        elif source == "duolingo" and action == "Course progress":
            # A language may also be a name or place. The typed course field
            # permits the exact approved category, never arbitrary free text.
            course = unicodedata.normalize("NFKC", context.partition(" · ")[0]).strip().casefold()
            return course if course in self.languages else ""
        elif source in prep.CALENDARS:
            if cancelled(action):
                # Include a local veto even when its title cannot be projected.
                # The interview excludes cancelled actions and linked plans.
                return "cancelled"
            if action in ("Scheduled flight leg","Scheduled flight journey"):
                return "scheduled travel"
            fields = [title if title is not None else context.partition(' · ')[0]]
        elif source=='twitter' and action=='following':
            parts = context.split(' · ')
            fields = [bio if bio is not None else parts[2] if len(parts) == 3 else ""]
        elif source=='photos':
            if row.get('photo'):
                # Restrict frames to stock on-device classifier categories.
                # Never include OCR, captions, geotags or filenames.
                fields = labels
            elif action.startswith("On-device aggregate"):
                fields = [context.partition(' · ')[0]]
            else:
                fields = []
        elif source=="steam" and "never played" in context.casefold():
            return "unplayed library entry"
        else:
            fields = [context.partition(' · ')[0]]
        terms = list(dict.fromkeys(t for text in fields for t in self.tokens(text)))
        if typed_genre:
            terms.insert(0,typed_genre)
        # Remove order and punctuation, cap subject vocabulary per observation.
        out = ' '.join(sorted(set(terms[:10])))
        return out if safe(out,240) else ''

    def indirect(self, text):
        # No sentence, inferred traits or identifying details leave the host.
        chunks = re.split(r'[.!?。！？\r\n]+', _scrub(text))
        clean = [self.tokens(chunk) for chunk in chunks if not re.search(
            r"\b(?:never|no|not|none|denied|avoid|without|dislike|hate)\b|n['’]t\b",chunk,re.I)]
        counts = Counter(t for bag in clean for t in bag)
        return [t for t,n in sorted(counts.items(),key=lambda a:(-a[1],a[0])) if n>1][:90]


def _ties(row):
    """Local evidence of shared decisions. None of these values go to the reader."""
    if row.get("event"):
        yield ("event", row["event"])
    if row.get("photo"):
        for identifier in ("image_sha256", "upload_sha256"):
            if row.get(identifier):
                yield ("same frame", row[identifier])
        if row.get("date") or not row.get("event"):
            yield ("frame day", row.get("date"))
    if row["source"] in MUSIC:
        for record in (row, row.get("mirror") or {}):
            music = record.get("music") or {}
            for field in ("title", "album"):
                if value := key(music.get(field) or ""):
                    yield (field, value)
                    if field == "title" and (record.get("action") == "Library album"
                                             or music.get("resource_type") in ("albums", "library-albums")):
                        yield ("album", value)
            for field in ("isrc", "catalog_id"):
                if record.get(field):
                    yield (field, str(record[field]).casefold())


def components(rows):
    """Group before projecting, including bridges that produce no usable words."""
    parents, representatives = {}, {}

    def root(item):
        while item != parents[item]:
            parents[item] = parents[parents[item]]
            item = parents[item]
        return item

    for row in rows.values() if isinstance(rows, Mapping) else rows:
        if row["source"] in LOCAL or row["source"] in prep.PERSONALITY_PROVIDERS:
            continue
        token = row["source"], row["id"]
        check(token not in representatives, "duplicate inventory row")
        representatives[token] = None
        for tie in _ties(row):
            node = digest(tie)
            parents.setdefault(node, node)
            if representatives[token] is None:
                representatives[token] = node
            else:
                a, b = root(representatives[token]), root(node)
                parents[max(a, b)] = min(a, b)
    return {token: root(node) if node else None for token, node in representatives.items()}


def entry(row, text, *, groups=None):
    """Non-exported identifiers preserve source isolation, mirrors and cancellations."""
    check(row['source'] in prep.SUPPORTED and safe(row['action'], 90)
          and row['source'] not in LOCAL and row['source'] not in prep.PERSONALITY_PROVIDERS
          and safe(text, 240))
    token = row["source"], row["id"]
    if groups is None:
        groups = components([row])
    check(token in groups, "row missing from component inventory")
    return dict(id=digest([row['source'], row['id']]), source=row['source'], action=row['action'],
                event=groups[token], date=None, context=text)


# Generate this vocabulary before looking at any purchases. Public taxonomy
# prompts must never include an owner's examples, past labels or candidate words.
CATALOG = ("arts, crafts and performing arts", "sport, games and outdoor recreation",
           "cooking, gardening and pet toys", "building, making, tools and electronics",
           "books, learning, media, collecting and hobbies")


def public_terms(values):
    if not isinstance(values, str):
        return set()
    return {t for t in values.split() if re.fullmatch("[a-z]{3,22}", t)
            and not _RISK.search(t) and safe(t) and t not in _DULL}


def merchandise(words, allowed):
    """Positive match against the same public vocabulary for every account."""
    return " ".join(w for w in words.split() if w in allowed)
