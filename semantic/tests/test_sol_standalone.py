"""Offline owner-only test. No real archive or prior reference needed."""
import gzip
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import zlib

from written_ontology.sol_archive import read, supplement
from written_ontology.sol_standalone import prepare_account, ranking
from written_ontology.sol_report import _evidence

KEY = b"fake owner key for testing"
DATE = "2025-01-02T17:00:00Z"


def event(source, title="Watercolor studio", start=DATE, **extra):
    return dict(source=source, data_type="event", name=title, item_id=source+"-1",extra=dict(start=start,**extra))


def data(rows):
    return dict(records=rows, connections=["apple_calendar","google_calendar","outlook_calendar","youtube",
              "user","amazon","twitter","health","music_library","apple_music"],at="2025-04-01T00:00:00Z")


def claim(*ids):
    return dict(label="Scheduled studio session",reason="One calendar appointment.",ids=list(ids),
                confidence="tentative",kind="experience")


class StandaloneTest(TestCase):
    def test_recording_identifiers_require_public_fields_and_song_scope(self):
        song = dict(source="apple_music", data_type="library_song", item_id="123456789",
                    name="Clay", creator="Studio", extra={})
        old = prepare_account(data([song]), KEY)[0]
        ids = dict(isrc="USZZ12412345", catalog_id="123456780")
        for extra in (dict(isrc="local-id", catalog_id="i.987654321"),
                      dict(isrc="12-AAA-00-00000", catalog_id="000000"),
                      dict(isrc="USZZ12412345 extra", catalog_id="12.3456")):
            self.assertEqual(prepare_account(data([dict(song, extra=extra)]), KEY)[0], old)
        for kind, resource in (("library_album","albums"), ("playlist_item","music-videos"),
                               ("recently_played","stations"), ("library_artist","artists")):
            row = dict(song, data_type=kind, extra=dict(ids, resource_type=resource))
            card, = prepare_account(data([row]), KEY)[0]
            self.assertNotIn("isrc", card)
            self.assertNotIn("catalog_id", card)
        row = dict(song, data_type="recently_played", extra=dict(ids, resource_type="songs"))
        card, = prepare_account(data([row]), KEY)[0]
        self.assertEqual((card["isrc"],card["catalog_id"]), ("USZZ12412345","123456780"))
        for rows in ([dict(song, extra=ids), dict(song, data_type="playlist_item")],
                     [dict(song, data_type="playlist_item"), dict(song, extra=ids)]):
            rows.append(dict(song, name="", data_type="rating", extra={"value":1}))
            like = prepare_account(data(rows), KEY)[0][-1]
            self.assertEqual((like["isrc"],like["catalog_id"]), ("USZZ12412345","123456780"))

    def test_owner_and_mask(self):
        rows=[event("apple_calendar",synthetic=True),event("google_calendar",excluded=True),
              event("outlook_calendar",removed_at=DATE),event("other_calendar"),
              dict(source="user", data_type="bio", name="blind answer key")]
        self.assertFalse(prepare_account(data(rows),KEY)[0])
        for field in ({"revoked_at":DATE},{"synthetic":True},{"connections":"apple_calendar"}):
            with self.assertRaises(ValueError):
                prepare_account(dict(data(rows),**field),KEY)

    def test_mirrors_and_unequal_actions(self):
        rows=[event("apple_calendar"),event("google_calendar",start="2025-01-02T12:00:00-05:00"),
              event("outlook_calendar",start="2026-01-01T13:00:00Z")]
        cards,_,_=prepare_account(data(rows),KEY)
        self.assertEqual(cards[0]["event"],cards[1]["event"])
        self.assertEqual(cards[2]["action"],"Future plan")
        idx={r["id"]:r for r in cards}
        one=ranking(idx,{"x":claim(cards[0]["id"])},"2025-04-01")[0]
        two=ranking(idx,{"x":claim(cards[0]["id"],cards[1]["id"])},"2025-04-01")[0]
        self.assertEqual((one["score"],two["event_count"],two["source_count"]),(two["score"],1,1))

    def test_x_and_activity_labels(self):
        snapshot=data([dict(source="health",data_type="activity_day",name="2025-02-01",extra={"steps":"8500"}),
                       dict(source="health",data_type="activity_hour",name="9",extra={"hour":"9"})])
        snapshot["archives"]=[dict(endpoint="following",items=[dict(name="Withheld",protected=True),
                                                                dict(id="41",username="studioprints")])]
        cards,_,_=prepare_account(snapshot,KEY)
        self.assertEqual([r["date"] for r in cards],["2025-02-01",None,None])
        self.assertNotIn("Withheld",str(cards))
        self.assertEqual(cards[-1]["action"],"following")

    def test_archive_format_deduplication_and_hash_check(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            def page(name, d):
                (folder/(name+".json.gz")).write_bytes(gzip.compress(json.dumps(d).encode()))
            raw=json.dumps({"source":"music_library","objects":[]}).encode()
            legacy=folder/"legacy.json.gz"
            legacy.write_bytes(zlib.compress(raw)[2:-4])
            self.assertEqual(read(legacy)["source"],"music_library")
            d={"source":"youtube","capture_run_id":"a"}
            page("manifest",dict(d,capture_status="complete"))
            b=json.dumps({"items":[dict(id=str(i),snippet={"title":"Studio "+str(i)})for i in (1,2,2)]})
            obj=dict(d,body_bytes=len(b),body_sha256=hashlib.sha256(b.encode()).hexdigest(),
                     body_utf8=b,endpoint="/videos",url="https://example.org?myRating=like")
            page("api",obj)
            s=data([dict(source="youtube",data_type="liked_video",item_id="1")])
            cards,_,stats=supplement(folder,s,KEY)
            self.assertEqual(stats["unique_liked_videos"],2)
            self.assertEqual(len(cards),1)
            self.assertIn("Studio 2",cards[0]["context"])
            page("api",dict(obj,body_sha256="invalid"))
            with self.assertRaises(ValueError):
                supplement(folder,s,KEY)

    def test_images_can_only_link_to_numbered_files(self):
        description=dict(source="photos",id="P0001",action="Screenshot",event=None,date=None,
                         context="<script>unsafe</script>",photo=True)
        self.assertIn("photos/P0001.jpg",_evidence(description))
        self.assertNotIn("<script>",_evidence(description))
        self.assertNotIn("<img",_evidence(dict(description,id="../../secret")))
