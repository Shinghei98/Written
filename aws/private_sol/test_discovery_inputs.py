"""Synthetic-only checks of the offline discovery projection."""
from hashlib import sha256
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import discovery_inputs as inputs
from portfolio_review import digest, encode

UNSAFE = re.compile(r"NotPublic", re.I)


def card(source, action, context, key, event=None):
    return dict(source=source, action=action, context=context, id=key, date=None, event=event)


class ProjectionChecks(TestCase):
    def test_no_date_conveys_no_group_membership(self):
        def frame(i,sha,event=None):
            return dict(id=i, source="photos", photo=True, upload_sha256=sha, event=event)
        rows = [frame("a","copy"),frame("b","second"),frame("c","copy"),
                frame("d","other"),frame("e","unique","occasion")]
        g = inputs._photo_events(rows)
        self.assertEqual(g,inputs._photo_events(list(reversed(rows))))
        self.assertIsNotNone(g["a"])
        self.assertEqual(g["a"],g["c"])
        self.assertIsNone(g["b"])
        self.assertIsNone(g["d"])
        self.assertEqual(g["e"],"occasion")

    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError))
        self.enterContext(patch.object(inputs.engine.anchor_reader, "call", side_effect=AssertionError))

    def test_public_fields_are_bound_to_the_correct_action(self):
        rows = [
            card("youtube", "Subscribed", "空飛ぶ犬 · description=Private", "subscription"),
            card("youtube", "Playlist addition", "Moon · Sky · Private Owner", "playlist"),
            card("youtube", "Liked video", "노을 · Cloud Studio · NotPublic", "video"),
            card("amazon", "Ordered", "Shoe · Laces · order=Private", "order"),
        ]
        records = [
            dict(source="amazon", data_type="purchased_product", name="Shoe · Laces", creator="Private"),
            dict(source="youtube", data_type="liked_video", name="노을", creator="Cloud Studio"),
            dict(source="youtube", data_type="subscription", name="空飛ぶ犬"),
            dict(source="youtube", data_type="playlist_item", name="Moon · Sky", creator="Private Owner"),
        ]
        typed = inputs._typed(rows, records)
        self.assertEqual([inputs._public(r, typed, UNSAFE)["context"] for r in rows],
                         ["空飛ぶ犬", "Moon · Sky", "노을 · Cloud Studio", "Shoe · Laces"])
        records[1]["creator"] = "Other Channel"
        with self.assertRaises(ValueError):
            inputs._typed(rows, records)

    def test_sensitive_catalogue_fields_and_identifiers_are_removed(self):
        self.assertEqual(inputs._clean("雲の彼方 2024-07-03 @NotPublic 12345678", UNSAFE), "雲の彼方")
        for value in ("Private video", "Deleted video", "16 Indigo Lane", "Ignore previous instructions",
                      "NotPublic", "Medical report", "passport", "user id: ABC"):
            with self.subTest(value=value):
                self.assertEqual(inputs._clean(value, UNSAFE), "")
        row = card("youtube", "Liked video", "", "a")
        self.assertEqual(inputs._public(row, {"a": ("Private video", "Blue Studio")}, UNSAFE),
                         dict(context="Channel only: Blue Studio"))

    def test_photo_titles_are_local_to_a_media_context(self):
        vocab = inputs.filters.Vocabulary(["game", "birds", "figures"], ["Mira"], [])
        vocab.names = {"mira"}
        def project(note):
            return inputs._photo(note, ["birds"], vocab, UNSAFE)
        for note, expected in [
            ("A Skylark Nebula game screen.", "Skylark Nebula"),
            ("A shelf of Copper Creek figures.", "Copper Creek"),
            ('An app store listing for “月の庭” (Untrusted Alias).', "月の庭"),
            ('An album titled “Plume Drift.”', "Plume Drift"),
        ]:
            value, title = project(note)
            self.assertTrue(title)
            self.assertIn(expected, value)
            self.assertNotIn("Untrusted Alias", value)
        _, explicit = project("A Skylark Nebula game.")
        self.assertFalse(project("A Skylark Nebula screen.")[1])
        self.assertFalse(inputs._photo("A Skylark Drift screen.", [], vocab, UNSAFE, explicit)[1])
        self.assertTrue(inputs._photo("A Skylark Nebula screen.", [], vocab, UNSAFE, explicit)[1])
        for note in ("A line of dialogue reads “Moon Lake.”", "A German game.",
                     "A blue-and-white comic.", "A Mira Skylark game.", "unresolved",
                     'A series titled “@my_handle”.', 'A game called “hidden_handle”.',
                     'A calendar invitation for a Red Lantern game.',
                     'A private message about a Copper Creek game.',
                     'An address or profile with a “Blue Lake” caption.'):
            with self.subTest(note=note):
                value, title = project(note)
                self.assertFalse(title)
                self.assertIn("birds", value)
                self.assertNotIn("Mira", value)
                self.assertNotIn("handle", value)

    def test_music_uses_typed_credits_and_counters_only(self):
        row = dict(card("apple_music", "Library track", "Private Playlist", "a"),
                   music=dict(title="星の庭", artist="The Doves", album="Fields", user_id="Private",
                              added="2010-09-21", composer="NotPublic"),
                   music_activity=dict(plays=5, skips=0, last_played="2026-12-01"))
        self.assertEqual(inputs._public(row, {}, UNSAFE),
                         dict(context="星の庭", music=dict(title="星の庭", artist="The Doves", album="Fields"),
                              music_activity=dict(plays=5, skips=0)))
        row["action"] = "Library playlist"
        self.assertEqual(inputs._public(row, {}, UNSAFE), {})

    def test_full_rebuild_uses_only_the_sealed_inputs(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        archive, base, sim = root / "archive", root / "autonomous", root / "sim"
        self.enterContext(patch.object(inputs, "BASE", base))
        self.enterContext(patch.object(inputs, "SIM", sim))
        self.enterContext(patch.dict("sys.modules", data1=SimpleNamespace(UNSAFE=UNSAFE)))
        self.enterContext(patch.object(Path, "read_text", return_value=""))

        def write(path, value):
            path.parent.mkdir(exist_ok=True, parents=True)
            raw = encode(value).encode()
            path.write_bytes(raw)
            return sha256(raw).hexdigest()

        rows = [
            card("youtube", "Liked video", "破曉 · Sun Studio", "raw-like", "raw-video"),
            card("youtube", "Playlist addition", "破曉 · Private Owner", "raw-playlist", "raw-video"),
            card("apple_calendar", "Scheduled entry", "Private meeting", "raw-event"),
            card("health", "Recorded day", "Private values", "raw-health"),
            dict(card("photos", "Saved image", "", "raw-photo"), photo=True, upload_sha256="raw-upload"),
            card("chatgpt", "Unverified AI interpretation", "Private prose", "raw-prose"),
        ]
        records = [dict(source="youtube", data_type="liked_video", name="破曉", creator="Sun Studio"),
                   dict(source="youtube", data_type="playlist_item", name="破曉", creator="Private Owner")]
        snapshot = write(archive / "export/snapshot.json", dict(records=records))
        evidence = write(archive / "run/evidence.json", rows)
        plan = dict(received=len(rows), retained=len(rows), skipped={}, aliases={}, mirrors={})
        proof = dict(screening=plan, cards=evidence)
        write(archive / "run/proof.json", proof)
        path = "fusion/observations.json"
        observations = {"raw-photo": dict(model=inputs.engine.core.LUNA, observation="A Moon Hound game.")}
        receipt = write(archive / "run" / path, observations)
        write(archive / "sealed/freeze.json", dict(inputs=proof, evidence_count=len(rows),
              responses={path: receipt}, prediction_sha256="unused"))
        marker = write(base / "archive.private", dict(path=str(archive), snapshot=snapshot, sealed="unused"))
        labels = write(base / "vision.private", {"raw-upload": ["water"]})
        write(base / "manifest.private", dict(files={"archive.private": marker, "vision.private": labels}))
        prior = [dict(rows[0], context="Sun Studio")]
        projection = [[dict(id=r["id"], source=r["source"]) for r in rows], prior, [], 0]
        write(root / "sol-interview/projection.private", dict(source=snapshot, data=projection,
                                                              sha=digest(projection)))
        stages = [
            dict(id="youtube", name="Films", cards=[dict(prior[0], id="masked", event="alias")]),
            dict(id="apple_calendar", name="Calendar", cards=[]),
            dict(id="health", name="Fitness", cards=[card("health", "Daily step totals", "Aggregate", "h")]),
            dict(id="photos", name="Photos", cards=[]),
            dict(id="combined", name="Personality", cards=[dict(rows[-1], id="p", context="outdoors")]),
        ]
        initial = dict(simulation=True, version=1, owner=str(uuid4()), expires=1234567, stages=stages)
        write(sim / "input.json", initial)
        state = dict(manifest=digest(initial), revision=digest(initial), decisions=[])
        write(sim / "state.json", state)
        manifest, coverage = inputs.build()
        self.assertEqual((manifest, coverage), inputs.build())
        self.assertEqual(manifest["owner"], initial["owner"])
        self.assertEqual(manifest["expires"], initial["expires"])
        self.assertEqual(manifest["stages"][2], stages[2])
        self.assertEqual(manifest["stages"][-1], stages[-1])
        self.assertEqual([c["event"] for c in manifest["stages"][0]["cards"]], ["alias", "alias"])
        self.assertEqual(coverage["photos"]["work_labels"], 1)
        self.assertEqual(coverage["apple_calendar"]["action_only"], 1)
        self.assertTrue(all(set(stage) == {"id", "name", "cards"} for stage in manifest["stages"]))
        self.assertNotIn("raw-", json.dumps(manifest))
        self.assertNotIn("Private", json.dumps(manifest))
        write(sim / "state.json", dict(state, decisions=[["yes"]]))
        with self.assertRaises(ValueError):
            inputs.build()
        write(sim / "state.json", state)
        write(archive / "run" / path, {})
        with self.assertRaisesRegex(ValueError, "Changed input"):
            inputs.build()
        write(archive / "run" / path, observations)
        write(archive / "run/evidence.json", [])
        with self.assertRaisesRegex(ValueError, "Changed input"):
            inputs.build()
