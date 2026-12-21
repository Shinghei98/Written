"""Compare a single owner's linked replay files against the corresponding summary rows."""
import base64
from collections import Counter, defaultdict
import csv
from datetime import datetime
import gzip
from hashlib import sha256
import io
import json
import zlib

from .sol_standalone import _id, inactive, text, timestamp, _json


def read(path):
    payload = path.read_bytes()
    # The older iOS media library writer emitted raw DEFLATE under the same suffix.
    data = gzip.decompress(payload) if payload[:2] == b"\x1f\x8b" else zlib.decompress(payload, -15)
    return json.loads(data)


def supplement(folder, snapshot, key):
    if inactive(snapshot) or len(key) < 16:
        raise ValueError("Invalid owner export")
    active = set(snapshot["connections"])
    records = snapshot["records"]
    known = {r['item_id'] for r in records if r['data_type']=='liked_video' and r['source']=='youtube'}
    known_orders = {(r['extra'].get("order"), text(r["name"])) for r in records if r['data_type']=='purchased_product'}
    docs = [read(f) for f in sorted(folder.glob("*.json.gz"))]
    complete = {d["capture_run_id"]:d for d in docs if d.get("capture_status")=="complete"}
    stats, counts, unique = Counter(), Counter(), set()
    cards,groups = [],defaultdict(list)
    def add(packet, prefix, source, action, context, when, lineage):
        counts[prefix] += 1
        date = timestamp(when)
        row = dict(id=prefix+str(counts[prefix]).zfill(4),source=source,action=action,
                   context=context,date=date.date().isoformat() if date else None,
                   event="V"+_id(key,lineage))
        cards.append(row)
        groups[packet].append(row)
    for d in docs:
        src = d["source"]
        if ("amazon" if src=="amazon_orders" else src) not in active or inactive(d):
            continue
        if "capture_status" in d:
            continue
        if "capture_run_id" in d and d.get("capture_run_id") not in complete:
            raise ValueError("Incomplete archive")
        stats["files_read"] += 1
        if "body_utf8" in d or "body_base64" in d:
            buf = d["body_utf8"].encode() if "body_utf8" in d else base64.b64decode(d["body_base64"],validate=True)
            if len(buf)!=d["body_bytes"] or sha256(buf).hexdigest()!=d["body_sha256"]:
                raise ValueError("Damaged archive body")
            if src == "amazon_orders":
                for item in csv.DictReader(io.StringIO(buf.decode("utf-8-sig"))):
                    stats["order_lines"]+=1
                    name=text(item['product_title'])
                    ident=(item["order_id"],name)
                    if ident in known_orders: continue
                    known_orders.add(ident)
                    try: date=datetime.strptime(item["order_date"],"%B %d, %Y").date().isoformat()
                    except ValueError: date=None
                    add("archive_activity","B","amazon","Order line",name,date,"order|"+item['order_id'])
                continue
            body = json.loads(buf)
            items = body.get("items",body.get("value",body.get("data",[])))
        else:
            items = d.get("objects",[])
        if src=="youtube" and d["endpoint"].endswith("/videos"):
            from urllib.parse import parse_qs, urlsplit
            if parse_qs(urlsplit(d["url"]).query).get("myRating")!=["like"]:continue
            for item in items:
                if item["id"] in unique: continue
                unique.add(item["id"])
                stats["unique_liked_videos"]+=1
                if item["id"] in known: continue
                sn=item["snippet"]
                desc=" · ".join(text(x) for x in [sn["title"],sn.get("channelTitle"),item.get("contentDetails",{}).get("duration"),
                    "published "+sn.get("publishedAt","")[:10],(sn.get("description") or "")[:180],(sn.get("tags") or [])[:10]] if x)
                add("archive_video","R",src,"Liked video",desc,None,"video|"+item["id"])
        if src in {"apple_calendar","google_calendar","outlook_calendar"}:
            for item in items:
                if "start" not in item: continue
                stats["events_"+src]+=1
                date=item["start"]
                if isinstance(date,dict):
                    zone=date.get("timeZone","")
                    date=date.get("dateTime",date.get("date"))
                    if zone=="UTC" and date and "+" not in date and not date.endswith("Z"):date+="Z"
                t=timestamp(date)
                name=text(item.get("title") or item.get("summary") or item.get("subject"))
                action="Scheduled entry"
                if item.get("isCancelled") or item.get("status") in ("cancelled","canceled"):action="Cancelled entry"
                elif item.get("calendar_is_subscribed"):action="Subscribed calendar entry"
                elif t and t>timestamp(snapshot["at"]):action="Future plan"
                moment=t.isoformat() if t else "unresolved"
                parts=[name,"Start="+moment]
                for k in ("location","notes","description","categories","has_recurrence_rules","is_all_day","recurringEventId","type","calendar_is_subscribed","attendee_count","status","showAs","time_zone"):
                    if item.get(k):
                        parts.append(k+"="+("yes" if k=="recurringEventId" else text(item[k])))
                add("archive_activity","K",src,action," · ".join(parts),date,"calendar|"+moment+"|"+name.casefold())
        if src=="music_library":
            stats["on_device_music"]+=len(items)
        if src=="apple_music":
            stats["api_music_records"]+=len(items)
        if src=="duolingo":
            stats["course_rows"]+=sum(len(o.get("courses",[])) for o in body.get("users",[]))
    return cards,groups,dict(stats)


def stage(root, key):
    snapshot=json.loads((root/"data.json").read_bytes())
    cards,groups,stats=supplement(root/"raw",snapshot,key)
    for part,rows in groups.items():
        path=root/"text"/(part+".txt")
        with path.open("x") as f:
            for c in rows:
                f.write(_json([c["id"],c["source"],c["action"],c["date"],c["context"]])+"\n")
    (root/"supplement.json").write_text(_json(cards))
    (root/"archive-summary.json").write_text(_json(stats))
    print(stats,Counter(r["action"] for r in cards))

