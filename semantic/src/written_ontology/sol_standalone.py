"""Prepare permitted observations and rank validated claims."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import json
import re
import unicodedata
from .sol_evidence import purchase_order
from .sol_pipeline import _json, rank


def text(t):
    if t is None:
        return ""
    if isinstance(t, (dict, list)):
        t = _json(t)
    s = " ".join(unicodedata.normalize("NFKC", str(t)).split())
    s = re.sub(r"https?://\S+|[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}", " ", s)
    return re.sub(r"(?i)\b(?:access code|confirmation number|passcode|password|pin code|join code|meeting id)\s*[:#= -]*\S+", "", s).strip()


def timestamp(s):
    try:
        t = datetime.fromisoformat(str(s))
        return t.astimezone(timezone.utc) if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def inactive(r):
    return (any(str(r.get(k, "")).lower().strip() not in ("0", "", "false", "none") for k in
                ("synthetic", "is_synthetic", "deleted", "removed_at", "revoked_at", "excluded",
                 "is_excluded", "deleted_at", "excluded_at", "removed_by_user", "revoked", "removed"))
            or r.get("lifecycle_state", "active") != "active")


def _id(key, s):
    return hmac.new(key, s.encode(), sha256).hexdigest()[:12]


def _recording_ids(row):
    """Song metadata for local joins. A library item_id is never a catalogue ID."""
    extra = row.get("extra") or {}
    kind = row.get("data_type")
    if kind not in ("library_song", "playlist_item", "recently_played", "recently_added", "heavy_rotation"):
        return {}
    # A typed library_song is unambiguous even on devices without resource_type.
    resource = extra.get("resource_type") or ("library-songs" if kind == "library_song" else "")
    if resource not in ("songs", "library-songs"):
        return {}
    result = {}
    isrc = str(extra.get("isrc", "")).strip()
    if re.fullmatch(r"[A-Z]{2}-?[A-Z0-9]{3}-?[0-9]{2}-?[0-9]{5}", isrc, re.ASCII | re.I):
        result["isrc"] = isrc.replace("-", "").upper()
    catalog = str(extra.get("catalog_id", "")).strip()
    if re.fullmatch(r"[1-9][0-9]{4,19}", catalog):
        result["catalog_id"] = catalog
    return result


def _music_text(value):
    # Keep legitimate song words, but never pass a contact, code or identifier
    # embedded in an imported field. text() already removes emails, URLs and codes.
    return re.sub(r"\b\d{3}-\d{2,3}-\d{4}\b", "", text(value)).strip()


def _music_metadata(track, value):
    """Preserve the public catalogue fields independently of the display line."""
    fields = track.get("extra") or {}
    album = _music_text(fields.get("album"))
    detail = _music_text(track.get("detail"))
    if album and detail.startswith(album + ";"):
        # Apple also puts the intact album in detail when the extras use semicolons.
        album = detail
    return dict(title=_music_text(track.get("name")), artist=_music_text(track.get("creator")),
                album=album, composer=_music_text(fields.get("composer")),
                genre=_music_text(fields.get("genre") or fields.get("genres")),
                resource_type=_music_text(fields.get("resource_type")), value=_music_text(value))


def _music_activity(source, fields):
    """Action-specific fields only. Never parse counts out of titles or album names."""
    activity = {}
    for name in ("released", "last_played", "added", "date_added"):
        value = fields.get(name)
        if isinstance(value, str) and (timestamp(value) or (
                name == "released" and re.fullmatch(r"[0-9]{4}(?:-(?:0[1-9]|1[0-2]))?", value))):
            activity[name] = value
    # The cloud importer calls its cumulative counter play_count. Its device
    # counterpart calls it plays. Neither records distinct dated sessions.
    for name in ("plays", "skips", "play_count"):
        value = str(fields.get(name, ""))
        if re.fullmatch(r"[0-9]{1,10}", value):
            activity.setdefault("plays" if name == "play_count" else name, int(value))
    if source == "music_library" and str(fields.get("rating")) in {"1", "2", "3", "4", "5"}:
        activity["stars"] = int(fields["rating"])
    return activity


def prepare_account(snapshot, key, *, internal=False):
    if len(key) < 16 or inactive(snapshot) or not isinstance(snapshot.get("connections"), list):
        raise ValueError("A current private owner snapshot and private key are required")
    if not all(isinstance(s, str) for s in snapshot["connections"]):
        raise ValueError("Expected a verified list of connections")
    active = set(snapshot["connections"])
    cards, parts = [], defaultdict(list)
    rows = [r for r in snapshot["records"] if r["source"] in active
            and not inactive(r) and not inactive(r.get("extra") or {})]
    counters, excluded = Counter(), Counter()
    hour_profile = {}
    def add(section, prefix, src, action, context, when=None, group=None):
        counters[prefix] += 1
        code = prefix + str(counters[prefix]).zfill(4)
        date = timestamp(when)
        c = dict(id=code, source=src, action=action, context=context,
                 date=date.date().isoformat() if date else None,
                 event=("V" + _id(key, group)) if group else None)
        cards.append(c)
        parts[section].append(c)
        return c
    # Apple ratings refer to library songs. A later playlist copy may lack
    # the catalogue metadata supplied on that same library song.
    credits = {}
    for r in rows:
        if r["source"] == "apple_music" and r.get("name") and r.get("item_id"):
            ref = str(r["item_id"])
            if r["data_type"] == "library_song" or ref not in credits:
                credits[ref] = r
    # Each source contributes actions with original date semantics. A duplicated
    # library entry or an extra playlist occurrence is not an independent play.
    for r in rows:
        src, typ, e = r['source'], r['data_type'], r.get("extra") or {}
        name, creator, detail = (text(r.get(k)) for k in ("name", "creator", "detail"))
        keyname = str(r.get("item_id") or "")
        def fields(keys):
            return [k+"="+text(e[k]) for k in keys.split() if text(e.get(k))]
        def ctx(*args):
            return " · ".join(dict.fromkeys(v for v in args if v))
        if src == "user":
            excluded["withheld personal answers"] += 1
            continue
        if src in ("apple_music", "music_library"):
            track = r
            if typ == "rating":
                track = credits.get(keyname, {})
                name,creator = (text(track.get(k)) for k in ("name", "creator"))
            action = {"library_song":"Library track", "library_album":"Library album",
                      "library_artist":"Library artist", "library_playlist":"Library playlist",
                      "playlist_item":"Playlist item", "recently_added":"Recently added",
                      "recently_played":"Recently played", "recommendation":"Provider suggestion only",
                      "rating":"Explicit like" if str(e.get("value"))=="1" else "Rating",
                      "heavy_rotation":"Heavy rotation", "apple_music_subscription":"Account status"}.get(typ,typ)
            if typ == "apple_music_subscription":
                name,detail,creator="Music subscription","",""
            action_date = e.get("last_played") or e.get("date_added") or e.get("added")
            music = None
            if internal and track.get("data_type") in {
                    "library_song", "library_album", "library_artist", "playlist_item",
                    "recently_added", "recently_played", "heavy_rotation"}:
                candidate = _music_metadata(track, e.get("value"))
                if candidate["resource_type"].removeprefix("library-") in {"", "songs", "albums", "artists"}:
                    music = candidate
                    name, creator = music["title"], music["artist"]
                    # Display only public album details and the user's observed rating.
                    if detail != music["album"] and not (typ == "rating" and detail in ("liked","disliked")):
                        detail = ""
            desc = ctx(name,creator,detail,*fields("album composer genre genres released plays skips last_played added date_added value resource_type"))
            if not name and typ=="rating":
                desc = ctx("Item unavailable",detail,*fields("value"))
            group = ("music|"+name.casefold()+"|"+creator.casefold()) if name else None
            bucket="tracks" if typ in ("library_song","playlist_item","recently_played","rating") else "albums"
            card = add(bucket, "M", src, action, desc, action_date, group)
            card.update(_recording_ids(track))
            if music is not None:
                card["music"] = music
                # A rating may borrow a track's credits, never that track's activity.
                activity = _music_activity(src, e)
                if typ == "rating" and detail in ("liked", "disliked"):
                    activity["rating"] = detail
                if activity:
                    card["music_activity"] = activity
                card["context"] = _music_text(desc)
        elif src=="youtube":
            action={"subscription":"Subscribed","liked_video":"Liked video","playlist_item":"Playlist addition",
                    "playlist":"Playlist"}.get(typ,typ)
            desc=ctx(name,creator,detail,*fields("subscribed_at added_at published_at duration keywords tags topics item_count"))
            if internal:
                desc = ctx(desc, *fields("description playlist_title category_id language default_language"))
            when=e.get("added_at") or e.get("subscribed_at")
            add("video","Y",src,action,desc,when,"video|"+str(e.get("video_id") or keyname or name))
        elif src.endswith("_calendar"):
            if typ=="calendar":
                excluded["calendar containers"]+=1
                continue
            when=timestamp(e.get("start"))
            action="Scheduled entry"
            if str(e.get("cancelled","")).lower() in {"1","true"}: action="Cancelled entry"
            elif when and when>timestamp(snapshot["at"]): action="Future plan"
            elif str(e.get("booked","")).lower() in {"1","true"}: action="Booking recorded"
            moment=when.isoformat() if when else "unresolved"
            add("calendar","D",src,action,ctx(name,detail,*fields("start end all_day recurring invited booked show_as status location notes")),
                when,"calendar|"+moment+"|"+name.casefold())
        elif src=="health":
            if typ=="activity_hour":
                if internal:
                    # HealthKitDistiller aggregates the whole window into clock
                    # hours. One profile, no collection date or invented days.
                    hour = str(e.get("hour", ""))
                    values = ctx(*fields("steps share"))
                    if not re.fullmatch(r"(?:[01]?[0-9]|2[0-3])", hour) or not values:
                        excluded["incomplete hour bin"] += 1
                        continue
                    if hour_profile.setdefault(int(hour), values) != values:
                        raise ValueError("Conflicting Health hour summaries")
                else:
                    add("motion","H",src,"Aggregate by hour",ctx(*fields("hour steps share")),None,"all-hour-bins")
            elif typ=="activity_day":
                when = next((v for v in (name, keyname, e.get("start"))
                             if timestamp(v)), None)
                values = ctx(*fields("steps exercise_min active_kcal first_move"))
                if values:
                    add("motion","H",src,"Recorded day",values,when,"day|"+when if when else None)
                else:
                    excluded["empty activity day"] += 1
            elif typ=="workout":
                # detail is the device-local calendar day. started_at can fall
                # on the next UTC day and is retained as the exact instant.
                start = e.get("started_at") or e.get("start")
                when = detail if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", detail) and timestamp(detail) else start
                values = ctx(name,*fields("activity_type started_at duration_min distance_km energy_kcal"))
                if values:
                    add("motion","H",src,"Logged workout",values,when,"workout|"+keyname if keyname else None)
                else:
                    excluded["empty workout"] += 1
            else:
                excluded["non-activity Health record"] += 1
        elif src=="amazon":
            if typ=="order_scan":
                excluded["order import status"]+=1
                continue
            order = purchase_order(src, keyname, r.get("name"), e)
            add("purchases","A",src,"Ordered",ctx(name,detail,*fields("ordered")),e.get("ordered"),
                "order|"+order if order else None)
        elif src=="photos":
            label={"album":"Album", "photo_summary":"Library summary", "photo_label":"On-device aggregate image label",
                   "photo_animal":"On-device aggregate animal label"}.get(typ,typ)
            add("photoindex","L",src,label,ctx(name,detail,*fields("count photos first last confidence favourites analysed screenshots with_location distinct_places_11km")))
        elif src in {"steam","duolingo","prime_video","location"}:
            if typ=="profile":
                desc=ctx(*fields("current_course from_language joined motivation recent_activity_15d streak total_xp game_count steam_level"))
            elif src=="location":
                desc=ctx(*fields("city region country"))
            else:
                desc=ctx(name,detail,creator,*fields("learning from xp current status crowns playtime_forever playtime_2weeks rtime_last_played"))
            add("other","O",src,{"owned_game":"Game in library","course":"Course progress","profile":"Account activity",
                 "watchlist":"Watchlist entry","place":"Account location, not a trip"}.get(typ,typ),desc)
        else:
            excluded["other source "+src]+=1
    if hour_profile:
        profile = "; ".join(f"{h:02}:00 {v}" for h, v in sorted(hour_profile.items()))
        add("motion", "H", "health", "Step totals by clock hour across the window",
            profile, None, "all-hour-bins")
    if "twitter" in active:
        for pg in snapshot.get("archives") or ():
            endpoint=pg["endpoint"]
            if endpoint not in {"following","likes","bookmarks","authored"}:
                continue
            for item in pg.get("items") or []:
                if item.get("withheld") or item.get("protected") or inactive(item):
                    excluded["unavailable X item"]+=1
                    continue
                if endpoint=="following":
                    desc=" · ".join(text(item.get(k)) for k in ("name","username","description"))
                else:
                    desc=text((item.get("note_tweet") or {}).get("text") or item.get("text"))
                    if internal:
                        # Link-only bookmarks and reposts often have the entire
                        # subject in the link card. Do not fetch URLs or treat
                        # the linked author's words as the participant's own.
                        fragments = [desc]
                        for link in (item.get("entities") or {}).get("urls", []):
                            for k in ("title", "description", "display_url"):
                                if value := text(link.get(k)):
                                    fragments.append(f"Link {k}={value}")
                        for ref in item.get("referenced_tweets") or []:
                            if ref.get("type") in {"retweeted","quoted","replied_to"}:
                                fragments.append("Relation=" + ref["type"])
                        if item.get("lang"):
                            fragments.append("Language=" + text(item["lang"]))
                        desc = " · ".join(dict.fromkeys(filter(None, fragments)))
                add("other","X","twitter",endpoint,desc,item.get("created_at") if endpoint=="authored" else None,
                    ("X-user|" if internal and endpoint=="following" else "X|")+str(item.get("id") or desc))
    return cards,parts,excluded


def load(path):
    return json.loads(path.read_bytes())


def document(path, value):
    with path.open("x", encoding="utf-8") as stream:
        stream.write(value if isinstance(value,str) else _json(value))
    path.chmod(0o400)


def ranking(idx, claims, at):
    """Number the accepted global findings in response order, retaining evidence diagnostics."""
    extra={s:(s,s) for s in {c["source"]for c in idx.values()}}
    extra.update({"profile_photos":("photos","photos"),"health":("fitness","fitness")})
    output=[]
    for position,(code,claim) in enumerate(claims.items(), 1):
        row=rank(claim,idx,at,extra_layout=extra)
        row["id"]=f"C{position:03}"
        row["draft_key"]=code
        row["basis"]="inferred" if row["kind"]!="experience" else "interpretation of records"
        row["group_word"]="evidence group"
        row["source_count"]=len({("calendar" if s.endswith("_calendar") else
                                  "photos" if s in {"photos","profile_photos"} else
                                  "music" if s in {"apple_music","music_library"} else s)
                                 for s in row["sources"]})
        output.append(row)
    return output
