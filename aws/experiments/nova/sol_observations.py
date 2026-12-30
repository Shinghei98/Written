"""Build global rows before discovery from authorized *pre-inference* imports.

The host resolves public catalogue permissions, on-device labels, screened
vocabulary, titles and bios. A denied catalogue field can only contribute
through the separate, closed-vocabulary projection. Never use a model's
photo description, private calendar strings or prior claims as catalogue data.
"""
from collections import defaultdict
import re

import automatic_evidence as filters
from automatic_pipeline import project_inventory, closed_terms
import prepare_internal_recall as prep
from portfolio_review import check, digest, safe
from written_ontology.v1 import diagnosticity


# Importer action vocabulary only. A legacy import may include a free-text
# action string even when its source and ID are valid.
_ACTIONS = {
    "apple_music":{"Library track","Library album","Library artist","Library playlist",
                   "Playlist item","Recently added","Recently played","Heavy rotation",
                   "Explicit like","Rating","library_music_video"},
    "music_library":{"Library track"},
    "youtube":{"Subscribed","Liked video","Playlist addition","Playlist"},
    "photos":set(prep.ACTIONS.values()) | {"On-device aggregate image label",
              "On-device aggregate animal label","Album","Library summary"},
    "twitter":{"following","likes","bookmarks","authored"},
    "steam":{"Game in library","recently_played","Account activity"},
    "duolingo":{"Course progress","Account activity","achievement","streak"},
    **{s:{"Ordered","Saved pet profile"} for s in prep.RETAIL},
    **{s:set(m.values()) for s,m in prep.MEDIA_ACTIONS.items()},
    **{s:set(prep.VIDEO_ACTIONS.values()) for s in prep.VIDEO},
    **{s:{"Unverified AI interpretation"} for s in prep.PERSONALITY_PROVIDERS},
    **{s:{"Scheduled entry","Scheduled flight leg","Scheduled flight journey",
          "Booking recorded","Future plan","Recurring calendar series",
          "Undated calendar entry","Calendar time block"} for s in prep.CALENDARS},
}


def known_action(r):
    return r["action"] in _ACTIONS.get(r["source"], ())


def _value(text):
    return " ".join(text.split())


def _plain(text):
    return safe(text,500) and not filters._RISK.search(text) and not re.search(r"\d{6,}", text)


def _catalogue(r, permit):
    source, action = r["source"], r["action"]
    context = r["context"].split(" · ")
    if source in filters.MUSIC:
        m = r.get("music") or {}
        if not m.get("title") or action == "Library playlist":
            return {}
        music = {k:_value(m[k]) for k in ("title","artist","album","genre","composer")
                 if m.get(k) and _plain(_value(m[k])) and permit(r,k,_value(m[k]))}
        if "title" not in music:
            return {}
        if m.get("resource_type") in {"library-albums","library-artists","library-songs","songs"}:
            music["resource_type"] = m["resource_type"]
        counts = {}
        for k,v in r.get("music_activity",{}).items():
            if k in {"plays","skips"} and type(v) is int and v >= 0:
                counts[k] = v
            if k == "rating" and str(v) in ("-1","0","1"):
                counts[k] = int(v)
            if k == "rating" and v in ("liked","disliked"):
                counts[k] = 1 if v == "liked" else -1
            if k == "stars" and type(v) is int and 1 <= v <= 5:
                counts[k] = v
        return dict(context=music["title"], music=music, music_activity=counts)
    if source == "youtube" and action == "Liked video":
        title = _value(re.sub(r"\s+#[\w_]+","",context[0])[:87])
        if not _plain(title) or not permit(r,"title",title):
            return {}
        if len(context)>1 and "=" not in context[1] and context[1] not in title:
            channel = _value(context[1][:41])
            if _plain(channel) and permit(r,"channel",channel):
                title += " · " + channel
        return dict(context=title)
    if source in prep.RETAIL and action == "Ordered":
        title = _value(context[0][:85])
        if _plain(title) and permit(r,"title",title):
            return dict(context=title)
    if source == "steam" and action == "Game in library":
        title = _value(context[0])
        if _plain(title) and permit(r,"title",title):
            suffix = " · Never played" if "never played" in r["context"].casefold() else ""
            return dict(context=title+suffix)
    return {}


def _card(row, fields):
    return dict(id=row["id"], event=row.get("event"), source=row["source"],
                action=row["action"], date=None, **fields)


def project(rows, *, vocabulary, public, retail, details, permit):
    """One pass in import order. No selection by relevance or inferred topic."""
    rows = list(rows)
    check(len({r["id"] for r in rows}) == len(rows))
    groups = defaultdict(list)
    for r in rows:
        check(not {"answer","claim","relationship","inference","hypothesis","confidence",
                   "scan","caption","testimony"}.intersection(r))
        check(not r.get("photo") or not r["context"], "expected original image inventory")
        check(r["source"] in prep.SUPPORTED | prep.PERSONALITY_PROVIDERS)
        if r["source"] not in filters.LOCAL:
            groups["apple_music" if r["source"] in filters.MUSIC else r["source"]].append(r)
    cards = {}
    photo_events = {}
    for app, items in groups.items():
        if app == "photos":
            frames = [dict(r, date=None, event=r.get("event") or digest(["frame",r["id"]]))
                      for r in items if r.get("photo")]
            frame_groups = filters.components(frames)
            by_group = defaultdict(list)
            for r in items:
                if r.get("photo"):
                    by_group[frame_groups["photos",r["id"]]].append(r.get("event"))
            for r in items:
                if r.get("photo"):
                    group = frame_groups["photos",r["id"]]
                    events = by_group[group]
                    photo_events[r["id"]] = r.get("event") if len(events)==1 else group
        vocab = vocabulary(app)
        words, _ = project_inventory(items,vocab,public,retail,details)
        fallback = {r["id"]:r["context"] for r in words}
        components = filters.components(items)
        veto = {components.get((r["source"],r["id"])) for r in items
                if diagnosticity.cancelled(r["action"])} - {None}
        for r in items:
            s, n = r["source"], r["id"]
            if diagnosticity.cancelled(r["action"]) or components.get((s,n)) in veto:
                continue
            if s in prep.PERSONALITY_PROVIDERS:
                # An AI summary is never positive evidence. Do not attach a
                # pooled tag to another document when there are several.
                if r["action"] == "Unverified AI interpretation":
                    own = sorted(set(vocab.indirect(r["context"])) & set(public))[:90]
                    if own:
                        text = " ".join(own)
                        cards[n] = _card(r,dict(context=text[:501].rsplit(" ",1)[0]
                                                if len(text) > 500 else text))
                continue
            check(known_action(r), "unexpected action")
            fields = _catalogue(r,permit)
            if not fields:
                if s in filters.MUSIC and (r["action"]=="Rating" or "rating" in r.get("music_activity",{})):
                    continue
                text = fallback.get(digest([s,n]),"")
                if not (s in prep.CALENDARS and r["action"] in
                        ("Scheduled flight leg","Scheduled flight journey")):
                    text = closed_terms(text,public)
                if not text:
                    continue
                fields = dict(context=text)
            card = _card(r,fields)
            if r.get("photo"):
                # Keep actual duplicate frames together even across distinct
                # event keys. Same-day proximity alone is not a duplicate.
                card["event"] = photo_events[n]
            if r.get("mirror") and "music" in fields:
                other = r["mirror"]
                # Reuse only compatible credits from the importer's verified
                # pair. Do not unlock another field with a second description.
                extra = _catalogue(other,permit)
                if extra and all(v == fields["music"].get(k) for k,v in extra["music"].items()
                                 if k!="resource_type"):
                    card["mirror"] = _card(other,extra)
            cards[n] = card
    return [cards[r["id"]] for r in rows if r["id"] in cards]
