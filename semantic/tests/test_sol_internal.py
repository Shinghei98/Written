"""Cold-start packets from two invented owners. No model or network access."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase, skipUnless
from unittest.mock import patch

from written_ontology import sol_recall as recall
from written_ontology.sol_recall import DIRECT, TEXT, sha, source_index
from written_ontology.sol_standalone import ranking

TOOLS = Path(__file__).resolve().parents[2] / "tools"
with patch.object(sys, "path", [str(TOOLS), *sys.path]):
    from prepare_internal_recall import SUPPORTED, prepare

ONE = "00000000-0000-4000-8000-000000000001"
TWO = "00000000-0000-4000-8000-000000000002"
AT = "2025-06-10T15:00:00Z"


def save(path, data):
    path.write_text(json.dumps(data))
    return path


def receipt(owner=ONE, sources=("steam",)):
    return dict(schema="written-internal-recall-v1", purpose="private_profile_evaluation",
                owner_id=owner, allowed_sources=list(sources), model="gpt-6.2-sol", issued_at=AT, active=True)


def snapshot(owner=ONE, sources=("steam",)):
    return dict(owner_id=owner, at=AT,
                connections=[dict(owner_id=owner, source=s, active=True) for s in sources],
                records=[dict(owner_id=owner, source="steam", action="Game in library",
                              context="Synthetic ceramics simulation", date="2025-03", event="outing-A")])


class InternalPackets(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.key = self.base/"key"
        self.key.write_bytes(b"testing-key-for-invented-owners")
        self.out = self.base/"run"

    def stage(self, data=None, consent=None, *, owner=ONE, sources=("steam",), **options):
        with patch.object(sys, "path", [str(TOOLS), *sys.path]):
            return prepare(owner_id=owner, sources=sources, output=self.out, key=self.key,
                           snapshot=save(self.base/"snapshot.json", data or snapshot(owner, sources)),
                           consent=save(self.base/"receipt.json", consent or receipt(owner, sources)), **options)

    def test_new_account_cannot_reuse_old_identifiers_or_answers(self):
        data = snapshot()
        data["records"][0].update(id="previous-id", stable_id="old-owner-key", notes="old answer")
        data["records"].extend([dict(owner_id=ONE, source="user", action="stated", context="private key"),
                                dict(owner_id=ONE, source="amazon", action="Ordered", context="outside scope")])
        data["records"].append(data["records"][0].copy())
        self.stage(data)
        cards = source_index(self.out)
        self.assertEqual(len(cards), 1)
        old = next(iter(cards.values()))
        for fragment in (ONE, "previous-id", "old-owner-key", "private key", "outside scope", "old answer", "outing-A"):
            self.assertNotIn(fragment, str(cards))
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(FileExistsError):
            self.stage()
        for run, owner in [("same", ONE), ("different", TWO)]:
            self.out = self.base/run
            self.stage(owner=owner)
            fresh = next(iter(source_index(self.out).values()))
            for field in ("id", "event", "stable_id"):
                self.assertEqual(fresh[field] == old[field], owner == ONE)

    def test_recording_ids_are_sealed_separately_from_model_text(self):
        sources = ("apple_music", "music_library")
        data = snapshot(sources=sources)
        song = dict(owner_id=ONE, source="apple_music", data_type="library_song",
                    item_id="private-item", name="Clay", creator="Studio")
        data["records"] = [
            dict(song, extra="album=Wheel;resource_type=library-songs;isrc=us-zz1-24-12345;catalog_id=123456789"),
            dict(song, source="music_library", item_id="987654321", extra={"album":"Wheel"}),
            dict(song, name="", creator="", data_type="rating", extra={"value":1}),
        ]
        consent = dict(schema="written-internal-import-v1", purpose="private_profile_evaluation",
                       owner_id=ONE, build="76")
        self.stage(data, consent=consent, sources=sources, incremental=True)
        cards = source_index(self.out)
        self.assertEqual(len(cards), 2)
        by_action = {c["action"]: c for c in cards.values()}
        device = by_action["Library track"]
        self.assertNotIn("catalog_id", device)
        for row in (device["mirror"], by_action["Explicit like"]):
            self.assertEqual((row["isrc"], row["catalog_id"]), ("USZZ12412345", "123456789"))
        for secret in ("private-item", "987654321"):
            self.assertNotIn(secret, str(cards))
        from written_ontology.observation_rows import rows
        packet = str(rows(cards.values()))
        self.assertFalse((self.out/"text").exists())
        self.assertNotIn("USZZ12412345", packet)
        self.assertNotIn("123456789", packet)

    def test_every_text_partition_is_sealed_and_readable(self):
        proof = self.stage()
        expected = {"text/"+part+".txt" for group in TEXT.values() for part in group}
        self.assertEqual(set(proof["inputs"]), expected)
        cards = source_index(self.out)
        keys = ("id", "source", "action", "date", "context")
        rows = [json.loads(line) for path in expected for line in (self.out/path).read_text().splitlines()]
        self.assertCountEqual(rows, [[card[k] for k in keys] for card in cards.values()])
        file = self.out/"text"/"other.txt"
        file.chmod(0o600)
        file.write_text("changed")
        with self.assertRaises(ValueError):
            source_index(self.out)

    def test_internal_cli_signs_only_the_current_reader_contract(self):
        grant = dict(schema="written-internal-import-v1", purpose="private_profile_evaluation", owner_id=ONE, build="76")
        command = [sys.executable, str(TOOLS/"prepare_internal_recall.py"), "--owner-id", ONE,
                   "--snapshot", str(save(self.base/"snapshot", snapshot())), "--key", str(self.key),
                   "--consent", str(save(self.base/"consent", grant)), "--output", str(self.out)]
        result = subprocess.run(command, cwd=self.base, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(TOOLS.parent/"semantic"/"src")))
        self.assertEqual(result.returncode,0,result.stderr)
        proof = json.loads((self.out/"proof.json").read_bytes())
        self.assertEqual(proof["review_mode"], DIRECT)
        self.assertEqual(proof["screening"]["retained"], 1)

    def test_cli_discovers_only_selected_current_evidence_without_a_baseline(self):
        sources = ("steam", "amazon")
        data = snapshot(sources=sources)
        data["records"].append(dict(owner_id=ONE, source="amazon", action="Ordered", context="Old purchase"))
        command = [sys.executable, str(TOOLS/"prepare_internal_recall.py"), "--owner-id", ONE,
                   "--snapshot", str(save(self.base/"snapshot", data)), "--key", str(self.key),
                   "--consent", str(save(self.base/"consent", receipt(sources=sources))),
                   "--source", "steam", "--output", str(self.out)]
        result = subprocess.run(command, cwd=self.base, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONPATH=str(TOOLS.parent/"semantic"/"src")))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(ONE, result.stdout)
        idx = source_index(self.out)
        self.assertNotIn("Old purchase", str(idx))
        self.assertEqual([card["source"] for card in idx.values()], ["steam"])
        self.assertFalse((self.out/"text"/"purchases.txt").read_text())
        self.assertFalse(list((self.out/"vision").iterdir()))

    def test_refuses_participant_mismatch_at_every_boundary(self):
        for scope in ("consent", "snapshot", "record", "connection", "payload"):
            data, grant = snapshot(), receipt()
            target = dict(consent=grant, snapshot=data, record=data["records"][0],
                          connection=data["connections"][0], payload=data["records"][0].setdefault("payload", {}))
            target[scope]["owner_id"] = TWO
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.stage(data, grant)
            self.assertFalse(self.out.exists())

    def test_source_selection_cannot_grant_access(self):
        for change in (dict(active=False), dict(active="yes"), dict(allowed_sources=[]),
                       dict(revoked_at=AT), dict(purpose="other"), dict(model="other"),
                       dict(issued_at="2099-01-01T00:00:00Z"), dict(schema="other")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage(consent=dict(receipt(), **change))
        for src in ("youtube", "google_calendar", "spotify", "health", "twitter", "user", "unknown"):
            with self.subTest(src=src), self.assertRaises(ValueError):
                self.stage(sources=(src,))
        self.assertIn("location", SUPPORTED)
        with self.assertRaises(ValueError):  # a build 75 grant could never include location
            self.stage(sources=("location",))
        with self.assertRaises(ValueError):
            self.stage(photos=self.base/"not-even-read")
        with self.assertRaises(ValueError):
            self.stage(data=dict(snapshot(), connections=[]))

    def test_invalid_receipt_fails_before_any_account_lookup(self):
        for change in (dict(allowed_sources=["steam", "steam"]),
                       dict(allowed_sources=["steam", "youtube"]),
                       dict(allowed_sources=["steam", 123]), dict(issued_at="2099-01-01T00:00:00Z")):
            grant = save(self.base/"bad-consent", dict(receipt(), **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare(owner_id=ONE, sources=["steam"], consent=grant, key=self.key, output=self.out,
                        snapshot=self.base/"missing-snapshot", connections=self.base/"missing-connections")
            self.assertFalse(self.out.exists())

    def test_inactive_connections_and_rows_never_contribute(self):
        for change in (dict(active=False), dict(synthetic=True), dict(origin="fixture"),
                       dict(status="EXCLUDED"), dict(is_active=False), dict(exclude_from_profile=True),
                       dict(is_excluded=True), dict(revoked_at=AT), dict(removed_by_user=True),
                       dict(deleted_at=AT), dict(extra={"markedRemoved": "1"})):
            data = snapshot()
            data["connections"][0].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage(data)
        data = snapshot()
        for change in (dict(synthetic=True), dict(excluded=True), dict(extra="removed_at=value"),
                       dict(payload={"is_synthetic": True}), dict(payload={"extra": {"marked_removed": "1"}})):
            data["records"].append(dict(data["records"][0], context="must not appear", **change))
        self.stage(data)
        self.assertNotIn("must not appear", str(source_index(self.out)))

    def test_current_calendar_filters_are_not_bypassed_by_prepared_records(self):
        sources = ("steam", "apple_calendar", "outlook_calendar")
        data = snapshot(sources=sources)
        for src in sources[1:]:
            data["records"].extend([
                dict(owner_id=ONE, source=src, action="Scheduled entry", context="must not appear"),
                dict(owner_id=ONE, source=src, data_type="event", name="must not appear",
                     extra={"start": AT, "sensitivity": "private", "provider": "Google"}),
            ])
        self.stage(data, sources=sources)
        self.assertEqual({c["source"] for c in source_index(self.out).values()}, {"steam"})

    def test_native_summary_export_and_wrapped_payload(self):
        sources = ("apple_music", "netflix", "amazon", "twitch", "apple_podcasts", "chewy", "steam")
        links = save(self.base/"connections", [dict(user_id=ONE, source=s, connected_at=AT) for s in sources])
        data = dict(user_id=ONE, captured_at=AT, table="summary_distilled_records", records=[])
        def add(src, kind, name, **extras):
            data["records"].append(dict(user_id=ONE, source=src, item_id="test", data_type=kind,
                                        name=name, creator="Fictional studio", **extras))
        add("apple_music", "library_song", "Clay", extra={"date_added": AT})
        add("netflix", "viewing", "Kiln", detail="2025-05-08")
        add("netflix", "watchlist", "Kiln")
        add("amazon", "purchased_product", "Glaze", extra={"order": "private-order", "ordered": AT})
        add("chewy", "purchased_product", "Dog lead", extra={"order": "private-order"})
        add("twitch", "followed_channel", "Wheel throwers", extra={"followed_at": AT})
        add("twitch", "profile", "must not appear")
        add("apple_podcasts", "podcast_episode", "Painting pots", extra={"progress": "0.2"})
        data["records"].append(dict(user_id=ONE, source="steam", source_record_id="123456",
                                    payload=dict(data_type="owned_game", name="Studio simulation")))
        self.stage(data, sources=sources, connections=links)
        cards = list(source_index(self.out).values())
        self.assertEqual({c["source"] for c in cards}, set(sources))
        self.assertEqual({c["action"] for c in cards if c["source"] == "netflix"}, {"Watched", "Watchlist entry"})
        self.assertIn("Fictional studio", str(cards))
        for bad in ("must not appear", "private-order", "123456"):
            self.assertNotIn(bad, str(cards))

    def test_expanded_calendar_keeps_scheduled_actions_and_source_filters(self):
        sources = ("steam", "apple_calendar")
        data = snapshot(sources=sources)
        event = dict(owner_id=ONE, source="apple_calendar", item_id="local-event",
                     data_type="event", name="Pottery studio introduction",
                     extra=dict(start=AT, cal_type="local", calendar="invented desk"))
        data["records"].extend([event, dict(event, name="hidden event", item_id="other",
                                          extra=dict(event["extra"], provider="Google", sensitivity="private"))])
        self.stage(data, sources=sources)
        self.assertNotIn("Pottery studio introduction", str(source_index(self.out)))
        self.out = self.base/"expanded"
        with self.assertRaises(ValueError):
            self.stage(data, sources=sources, full_context="yes")
        proof = self.stage(data, sources=sources, full_context=True)
        self.assertTrue(proof["full_context"])
        cards = [r for r in source_index(self.out).values() if r["source"] == "apple_calendar"]
        self.assertEqual([r["action"] for r in cards], ["Scheduled entry"])
        self.assertIn("Pottery studio introduction", cards[0]["context"])
        self.assertNotIn("hidden event", str(cards))

    @skipUnless(importlib.util.find_spec("PIL"), "Install the owner-images extra")
    def test_place_names_are_explicit_and_camera_only(self):
        from PIL import Image
        folder = self.base/"pictures"
        folder.mkdir()
        rows = []
        for i, kind in enumerate(["screenshot", "saved", "captured"]):
            name = f"{i:032x}.jpg"
            Image.new("RGB", (11, 11)).save(folder/name)
            rows.append(dict(file=name, kind=kind, created=AT, city="Imaginary Cliffs",
                             latitude="98.123", caption="past guess", owner_id=ONE, sha256=sha(folder/name)))
        save(folder/"manifest.json", dict(owner_id=ONE, photos=rows))
        self.stage(sources=("photos",), photos=folder)
        self.assertEqual(json.loads((self.out/"vision"/"sheet-01.json").read_bytes()), [])
        self.out = self.base/"expanded"
        self.stage(sources=("photos",), photos=folder, full_context=True)
        notes = json.loads((self.out/"vision"/"sheet-01.json").read_bytes())
        self.assertEqual([r[0] for r in notes], ["P0003"])
        self.assertIn("Imaginary Cliffs", notes[0][1])
        for withheld in ("98.123", "past guess", ONE):
            self.assertNotIn(withheld, str(notes))
        self.assertEqual(len(source_index(self.out)), 3)

    @skipUnless(importlib.util.find_spec("PIL"), "Install the owner-images extra")
    def test_internal_photos_bind_each_original_to_its_ocr_without_contact_sheets(self):
        from PIL import Image
        folder = self.base/"pictures"
        folder.mkdir()
        rows = []
        for i in range(26):
            name = f"{i:032x}.jpg"
            Image.new("RGB", (18, 12), (i*10, 30, 10)).save(folder/name)
            rows.append(dict(file=name, kind="captured", owner_id=ONE, sha256=sha(folder/name),
                             city="Clay Harbour", created=AT, event="one-visit"))
        save(folder/"manifest.json", dict(owner_id=ONE, visibility="visible-only-v1", photos=rows))
        consent = dict(schema="written-internal-import-v1", owner_id=ONE, build="76",
                       purpose="private_profile_evaluation")

        def read_local(scratch, staged):
            return {item["file"]: ["Clay"] for item in staged if (scratch/"jpg"/item["file"]).is_file()}

        with patch("prepare_internal_recall._scan_images", read_local):
            proof = self.stage(sources=("photos",), consent=consent, photos=folder)
        vision = self.out/"vision"
        self.assertFalse(list(vision.glob("sheet-*.jpg")))
        self.assertEqual(proof["image_review"], dict(uploaded=26, missing=0, ocr_scanned=26))
        index = source_index(self.out)
        self.assertEqual(len({r["event"] for r in index.values()}), 1)
        for i, count in ((1, 25), (2, 1)):
            notes = json.loads((vision/f"sheet-{i:02d}.json").read_bytes())
            self.assertEqual(len(notes), count)
            for key, entry in notes:
                self.assertEqual(entry["metadata"]["city"], "Clay Harbour")
                self.assertEqual(entry["ocr"], ["Clay"])
                self.assertEqual(entry["image"], f"images/{key}.jpg")
                image = vision/entry["image"]
                self.assertFalse(image.is_symlink())
                self.assertEqual(sha(image), rows[int(key[1:])-1]["sha256"])
        scans = recall.scans(self.out, index)
        notes = {key: dict(model="gpt-6-luna", request="a"*64, response="b"*64,
                           observation="Paint swatch") for key in index}
        with self.assertRaises(ValueError):
            recall.observe(index, dict(notes, P0027=notes["P0001"]), scans)
        recall.observe(index, notes, scans)

    @skipUnless(importlib.util.find_spec("PIL"), "Install the owner-images extra")
    def test_native_images_bound_to_owner_and_outing(self):
        from PIL import Image
        folder = self.base/"input"
        folder.mkdir()
        files, rows = {}, []
        for i in range(26):
            name = f"{i:032x}.jpg"
            img = Image.new("RGB", (23, 17), (128, 40, i*8))
            exif = Image.Exif()
            exif[270] = "private caption"
            img.save(folder/name, exif=exif)
            files[name] = sha(folder/name)
            rows.append(dict(file=name, kind=["screenshot", "saved", "captured"][i%3], created=AT,
                             event="synthetic-outing", city="private place", caption="prior prediction"))
        manifest = save(folder/"manifest.json", {"photos": rows, "written_at": AT})
        verified = dict(owner_id=ONE, manifest_sha256=sha(manifest), files=files)
        for change in (dict(owner_id=TWO), dict(manifest_sha256="bad"), dict(files={})):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.stage(sources=("photos",), photos=folder,
                           photo_receipt=save(self.base/"photo-receipt", dict(verified, **change)))
            self.assertFalse(self.out.exists())
        self.stage(sources=("photos",), photos=folder,
                   photo_receipt=save(self.base/"photo-receipt", verified))
        idx = source_index(self.out)
        self.assertEqual(set(idx), {f"P{i:04d}" for i in range(1, 27)})
        self.assertEqual({row["action"] for row in idx.values()}, {"Saved image", "Screenshot", "Camera capture"})
        self.assertFalse(any(c["context"] for c in idx.values()))
        self.assertEqual(len(list((self.out/"vision").glob("sheet-*.jpg"))), 2)
        self.assertNotIn("private place", str(idx))
        image = self.out/"vision"/"images"/"P0001.jpg"
        self.assertFalse(image.is_symlink())
        self.assertNotIn(b"private caption", image.read_bytes())
        claim = dict(label="An outing", kind="experience", reason="One outing.", confidence="tentative", ids=list(idx))
        self.assertEqual(ranking(idx, {"x": claim}, AT)[0]["event_count"], 1)
        # Timestamps by themselves cannot establish a shared outing.
        ungrouped = {i: dict(row, event=None) for i, row in idx.items()}
        self.assertEqual(ranking(ungrouped, {"x": claim}, AT)[0]["event_count"], 0)
        image.chmod(0o600)
        image.write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            source_index(self.out)
