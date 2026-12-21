"""Read explicitly supplied personal archives in memory, outside Written connections."""

from __future__ import annotations

import csv
import hmac
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, datetime
from html import unescape
from pathlib import Path
from urllib.parse import unquote_plus

from .sol_evidence import _clean, _excluded


_YOUTUBE = "personal_youtube"
_X = "personal_x"
_PRODUCT = "YouTube and YouTube Music"
_CHANNEL = re.compile(r"https://www\.youtube\.com/channel/(UC[\w-]{22})", re.ASCII)
_CONTACT = re.compile(
    r"(?:[a-z]+://|www\.|mailto:|tel:)\S+|[\w.+-]*@\S+|(?:[\w-]+\.)+[a-z]{2,}\b\S*|"
    r"\+?(?:\d[\s.()-]*){7,}", re.I
)
_PRIVATE = re.compile(
    r"\b(?:password|passcode|passphrase|secret|(?:access[ _-]?)?token|bearer|api[ _-]?key|verification code|"
    r"health|medical|therapy|doctor|hospital|diabetes|depression|anxiety)\b|"
    r"[\x00-\x08\x0b-\x1f\x7f\u200b\u202a-\u202e\ud800-\udfff]|"
    r"[a-z0-9_-]{25,}|密碼|密码|驗證碼|验证码|醫療|医疗|健康|病歷|病历", re.I
)


def _text(value, *, post=False):
    if not isinstance(value, str) or len(value) > 1024:
        return ""
    value = unicodedata.normalize("NFKC", unescape(value))
    if post:
        if re.search(r"^\s*RT\b|\b(?:RT|MT|via)\s*[:@]", value, re.I):
            return ""
        value = _CONTACT.sub(" ", value)
    if _CONTACT.search(value) or _PRIVATE.search(value) or not any(c.isalpha() for c in value):
        return ""
    return _clean(value)


def _files(folder, category, *names):
    # Only these layouts, never an unrestricted recursive scan of an archive.
    roots = ["", category] if category == "data" else [
        "", category, f"{_PRODUCT}/{category}", f"Takeout/{_PRODUCT}/{category}",
    ]
    for root in roots:
        base = folder
        for part in Path(root).parts:
            base /= part
            if base.is_symlink() or not base.is_dir():
                break
        else:
            for name in names:
                path = base / name
                if not path.is_symlink() and path.is_file():
                    yield path


def _rows(path):
    raw = path.read_text(encoding="utf-8-sig").strip()
    if path.name == "tweets.js":
        prefix = re.match(r"window\.YTD\.tweets\.part0\s*=\s*", raw)
        if not prefix:
            return
        raw = raw[prefix.end():].removesuffix(";")
    try:
        rows = json.loads(raw)
    except ValueError:
        raise ValueError(f"Invalid archive data in {path.name}") from None
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict) and not _excluded(row):
                yield row


def _csv(path, headers):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        if tuple(cell.strip().casefold() for cell in next(reader, [])) == headers:
            yield from (row for row in reader if len(row) == len(headers))


def _day(stamp):
    if isinstance(stamp, str):
        try:
            if stamp.endswith(" UTC"):
                stamp = stamp[:-4] + "Z"
            parsed = datetime.fromisoformat(stamp)
            if parsed.tzinfo:
                return parsed.astimezone(UTC).date().isoformat()
        except (ValueError, OverflowError):
            pass
    return None


def _history(folder, watch):
    filename = "watch-history.json" if watch else "search-history.json"
    prefixes = ("Watched ", "觀看了", "已觀看", "观看了", "观看过") if watch else (
        "Searched for ", "搜尋了", "已搜尋", "搜索了", "搜索过",
    )
    pattern = r"watch\?v=([\w-]{11})" if watch else r"results\?search_query=([^&\s]+)"
    for path in _files(folder, "history", filename):
        for row in _rows(path):
            if (row.get("header") != "YouTube" or row.get("products") != ["YouTube"]
                    or "source" in row or "extra" in row or row.get("details")):
                continue
            link = re.fullmatch(r"https://www\.youtube\.com/" + pattern + r"(?:&\S+)?",
                                str(row.get("titleUrl")), re.ASCII)
            title, day = row.get("title"), _day(row.get("time"))
            if not link or not day or not isinstance(title, str):
                continue
            prefix = next((p for p in prefixes if title.startswith(p)), None)
            if not prefix:
                continue
            subject = title[len(prefix):].strip().strip("「」“”")
            if not watch and unquote_plus(link[1]) != subject:
                continue
            context = _text(subject)
            if not context or (watch and context.casefold() in {
                    link[1].casefold(), "a video", "a deleted video", "private video", "deleted video"}):
                continue
            subtitles = row.get("subtitles")
            if watch and isinstance(subtitles, list) and len(subtitles) == 1:
                channel = subtitles[0]
                if (isinstance(channel, dict) and not _excluded(channel)
                        and _CHANNEL.fullmatch(str(channel.get("url"))) and (name := _text(channel.get("name")))):
                    context += f" · Channel={name}"
            yield context, link[1] if watch else context.casefold(), day


def _posts(folder):
    for path in _files(folder, "data", "tweets.js"):
        for wrapper in _rows(path):
            tweet = wrapper.get("tweet")
            if wrapper.keys() != {"tweet"} or not isinstance(tweet, dict) or _excluded(tweet):
                continue
            if (tweet.get("retweeted") is not False or any(tweet.get(k) for k in (
                    "retweeted_status", "retweeted_status_id", "retweeted_status_id_str", "truncated",
                    "is_quote_status", "quoted_status", "quoted_status_id_str", "quoted_status_id",
                    "user", "extra"))):
                continue
            identifier = tweet.get("id_str")
            if not isinstance(identifier, str) or not re.fullmatch("[0-9]{1,20}", identifier):
                continue
            try:
                stamp = datetime.strptime(str(tweet.get("created_at")), "%a %b %d %H:%M:%S %z %Y")
                day = stamp.astimezone(UTC).date().isoformat()
            except (ValueError, OverflowError):
                continue
            if context := _text(tweet.get("full_text"), post=True):
                yield context, identifier, day


def read_personal(folder: Path, key: bytes) -> tuple[list[dict], list[list[str]], dict]:
    """The caller must obtain permission for these original, owner-supplied files."""
    if len(key) < 16 or folder.is_symlink() or not folder.is_dir():
        raise ValueError("An archive directory and owner-specific key are required")
    cards, groups, videos = {}, defaultdict(list), {}

    def opaque(*parts):
        return hmac.digest(key, json.dumps(parts).encode(), "sha256").hex()[:16]

    def add(source, action, context, item, day=None):
        eid = "E" + opaque(source, action, item, day)
        if eid in cards:
            return
        event = "V" + opaque(source, day) if day else None
        cards[eid] = dict(id=eid, source=source, action=action, context=context,
                          date=day[:7] if day else None, event=event)
        groups[source, item].append(eid)

    for title, video, day in _history(folder, True):
        videos[video] = title
        add(_YOUTUBE, "Watched", title, video, day)
    for query, item, day in _history(folder, False):
        add(_YOUTUBE, "Searched", query, item, day)
    for path in _files(folder, "subscriptions", "subscriptions.csv"):
        for channel, url, title in _csv(path, ("channel id", "channel url", "channel title")):
            if (match := _CHANNEL.fullmatch(url)) and match[1] == channel and (name := _text(title)):
                add(_YOUTUBE, "Subscribed", name, channel)
    for path in _files(folder, "playlists", "Liked videos.csv", "Liked videos-videos.csv",
                       "Liked Videos.csv", "Liked Videos-videos.csv"):
        for video, stamp in _csv(path, ("video id", "playlist video creation timestamp")):
            if video in videos and (day := _day(stamp)):
                add(_YOUTUBE, "Liked video", videos[video], video, day)
    for text, post, day in _posts(folder):
        add(_X, "Authored post", text, post, day)

    counts = Counter(c["source"] for c in cards.values())
    coverage = {s: (f"{counts[s]} eligible cards. Events group actions on the same UTC day."
                    if counts[s] else "Unknown or unavailable") for s in (_YOUTUBE, _X)}
    return list(cards.values()), [sorted(v) for _, v in sorted(groups.items())], coverage
