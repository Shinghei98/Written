"""Draw an offline owner-only location audit from the dedicated debug export."""
from collections import Counter, defaultdict
from html import escape
import json
import os
from pathlib import Path
import sys
import numpy as np


def vector(lat, lon):
    y, x = np.radians([lat,lon])
    return np.array([np.cos(y)*np.cos(x),np.cos(y)*np.sin(x),np.sin(y)])


def run(location_file, manifest, gazetteer, out):
    os.umask(0o077)
    snapshot=json.loads(location_file.read_bytes())
    if not snapshot.get("complete"):
        raise ValueError("Wait for a complete scan")
    matched={r["file"] for r in json.loads(manifest.read_bytes())["photos"]}
    cities=list(json.loads(gazetteer.read_bytes()).values())
    coordinates=vector([r["latitude"] for r in cities],[r["longitude"] for r in cities]).T
    rows=defaultdict(list)
    stats=Counter()
    kept=[]
    for row in snapshot["photos"]:
        photo=row.get("photo_kit",{})
        original=row.get("original",{})
        a,b=photo.get("coordinate"),original.get("coordinate")
        in_manifest=row["file"] in matched
        stats["matched"]+=in_manifest
        stats["photo_kit"]+=bool(a)
        stats["original"]+=bool(b)
        stats["partial_gps"]+=bool(original.get("gps") and not b)
        if photo or original.get("gps") or original.get("iptc_places"):
            kept.append(row)
        if not (a or b):
            continue
        stats["usable"]+=1
        stats["matched_usable"]+=in_manifest
        pos=a or b
        diff=np.linalg.norm(coordinates-vector(pos["latitude"],pos["longitude"]),axis=1)
        closest=diff.argmin()
        c=cities[closest]
        key=f'{c["name"]} · {c["countrycode"]}'
        source="PhotoKit and original" if a and b else "PhotoKit" if a else "Original only"
        if a and b and np.linalg.norm(vector(a["latitude"],a["longitude"])-vector(b["latitude"],b["longitude"]))*6371>1:
            source+=" · locations differ by over a kilometre"
            stats["conflicts"]+=1
        rows[key].append([row.get("created","")[:10],row["kind"],source, f'{diff[closest]*6371:.1f} km',row["file"][:12]])
    out.mkdir(mode=0o700,parents=True,exist_ok=True)
    with (out/"location-metadata.json").open("x") as f:
        json.dump(dict(written_at=snapshot["written_at"],stats=stats,items=kept),f,ensure_ascii=False)
    sections=[]
    for k,items in sorted(rows.items(),key=lambda kv:-len(kv[1])):
        table="".join("<tr>"+"".join("<td>"+escape(t)+"</td>" for t in r)+"</tr>" for r in sorted(items))
        sections.append(f"<details><summary>{escape(k)} · {len(items)}</summary><div><table><thead>"
                        "<tr><th>UTC date</th><th>Type</th><th>Fix</th><th>Distance to city point</th>"
                        f"<th>File key</th></tr></thead><tbody>{table}</tbody></table></div></details>")
    s=f"""<!doctype html><html lang=en><meta charset=utf-8>
<meta http-equiv="Content-Security-Policy" content="default-src 'none';style-src 'unsafe-inline';base-uri 'none'">
<meta name=viewport content="width=device-width, initial-scale=1">
<title>Written · Private location check</title><style>
body{{background:#f6f5ef;color:#17302b;font:16px/1.5 system-ui;max-width:950px;margin:auto;padding:4vw}}
h1{{font:40px Georgia}}details{{border-radius:12px;background:white;margin:12px 0;padding:16px}}div{{overflow:auto}}
td,th{{text-align:left;padding:8px;border-bottom:1px solid #dfebe4}}summary{{cursor:pointer;font-weight:600}}</style>
<strong>WRITTEN · ON THIS MAC</strong><h1>Location coverage</h1>
<p>{len(snapshot["photos"]):,} library items · {stats['usable']} with complete coordinates · {stats['matched_usable']} in the Supabase photo set</p>
<p>PhotoKit supplied {stats['photo_kit']} valid positions. Original files supplied {stats['original']}, including
{stats['usable']-stats['photo_kit']} additional positions. {stats['partial_gps']} files have incomplete GPS fields.</p>
<p>Locations below are the nearest populated points in GeoNames, calculated offline. They can differ from the actual
municipality. A saved photo may originate elsewhere, and a coordinate alone does not prove a trip. Each row is a file.
No phone-only location has been used to grade the Supabase run.</p>
{''.join(sections)}<p>Offline locations from GeoNames via geonamescache. GeoNames data is licensed under CC BY 4.0.</p></html>"""
    with (out/"locations.html").open("x") as f:
        f.write(s)
    print(dict(stats),"groups",len(rows))


if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))

