"""Synthetic source inventory and photo transfers. No credentials, network, OCR or model."""
from contextlib import nullcontext
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import UUID

import personality_worker as worker
import source_files
from test_export_internal_recall import AT, Fake, OTHER, OWNER, PHOTO, encoded


SECOND = "b" * 32 + ".jpg"


class Local(Fake):
    def __init__(self, root):
        super().__init__()
        self.project, self.owner = "x" * 20, UUID(OWNER)
        self.root, self.cache_root = root, root / "cache"
        self.key = root / "key"
        self.key.write_bytes(b"k" * 32)
        self.cache_secret = b"synthetic" * 4
        self.objects = {source_files.ex.IMPORT: encoded(self.marker)}
        self.downloads = []

    def connection(self):
        return nullcontext(None)

    def files(self, db):
        return {k: [sha256(v).hexdigest(), len(v)] for k, v in self.objects.items()}

    def download(self, dest, name):
        self.downloads.append(name)
        dest.write_bytes(self.objects[name])


class View(worker.Live):
    def collaborator(self, owner):
        return self.project.collaborator(owner)

    def has_choice(self, owner):
        return source_files.ex.DECISION in self.inventory

    def connections(self, owner, selected):
        return deepcopy([x for x in self.project.links if selected is None or x["source"] in selected])

    def records(self, owner, source, kinds):
        return deepcopy([r for r in self.project.rows if r["source"] == source and r["data_type"] in kinds])

    def current_x_pages(self, owner):
        return deepcopy(self.project.pages)

    def superseded_preset(self, owner):
        return self.project.superseded_preset(owner)


class SourceTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project = Local(Path(scratch.name))
        self.obj = self.project.objects

    def test_original_receipts_and_requested_jobs_are_isolated(self):
        job = {"import_id": OTHER, "revision": "a"*64}
        paths = {source_files.job_folder(self.project.root, job, historical=generation)
                 for generation in (False, True, "v8", *source_files.HISTORICAL_READERS)}
        self.assertEqual(len(paths), 3 + len(source_files.HISTORICAL_READERS))

    def test_ineligible_connection_and_saved_decision(self):
        self.photos()
        p = self.project
        self.obj[SECOND] = self.obj[PHOTO]
        original = p.links[0]
        for flags in (dict(synthetic=True), dict(extra=dict(excluded=True)), dict(status="expired"),
                      dict(disconnected_at=AT), dict(expires_at=AT), dict(active=False)):
            p.links = [dict(original, **flags)]
            with self.subTest(flags=flags), self.assertRaises(ValueError):
                source_files.photo_inventory(p, View)
        p.links = [original]
        self.obj[source_files.ex.DECISION] = encoded(dict(p.grant, allowed_sources=["steam"]))
        with self.assertRaises(ValueError):
            source_files.photo_inventory(p, View)
        self.obj[source_files.ex.DECISION] = encoded(dict(p.grant, active=False))
        with self.assertRaises(ValueError):
            source_files.photo_inventory(p, View)
        del self.obj[source_files.ex.DECISION]
        p.enrolled = False
        with self.assertRaises(ValueError):
            source_files.photo_inventory(p, View)
        self.assertNotIn(PHOTO, p.downloads)

    def test_archived_items_still_need_permission_and_freshness(self):
        p = self.project
        p.pages = [dict(user_id=OWNER, captured_at=AT, endpoint="likes", run_id=OTHER,
                        items=[dict(id="1", extra=dict(expires_at=AT)), dict(id="2", withheld=True),
                               dict(id="3", status="Denied"), dict(id="4", text="Glaze")])]
        view = source_files._view(p, View, None)
        pages = source_files.ex._x_pages(view, p.owner, [dict(source="twitter", last_distilled_at=AT)])
        self.assertEqual([r["id"] for r in pages[0]["items"]], ["4"])

    def test_expired_replacement_cannot_supersede_an_earlier_preset(self):
        self.photos()
        self.obj[SECOND] = self.obj[PHOTO]
        p = self.project
        p.preset_version = "previous"
        self.obj[source_files.ex.DECISION] = encoded(dict(p.grant, build="75",
                                                  allowed_sources=sorted(source_files.ex.LEGACY_SOURCES)))
        p.links.append(dict(p.links[0], source="chatgpt"))
        p.rows.append(dict(p.rows[0], source="chatgpt", data_type="personality_v4",
                           item_id="current", extra=dict(expires_at=AT)))
        with self.assertRaises(ValueError):
            source_files.photo_inventory(p, View)

    def photos(self):
        from PIL import Image
        p = self.project
        p.links[0]["source"] = "photos"
        p.manifest["photos"].append(dict(kind="saved", file=SECOND, created=AT))
        self.obj[source_files.MANIFEST] = encoded(p.manifest)
        jpeg = BytesIO()
        Image.new("RGB", (12, 12), "blue").save(jpeg, "JPEG")
        self.obj[PHOTO] = jpeg.getvalue()
        self.obj["c" * 32 + ".jpg"] = b"orphan"

    def test_hidden_assets_filtered_before_download(self):
        self.photos()
        p = self.project
        self.obj[SECOND] = self.obj[PHOTO]
        p.manifest["photos"][1]["extra"] = {"isHidden": True}
        for number, veto in enumerate([{"hidden": True}, {"metadata": {"is_hidden": "yes"}},
                                       {"extra": "hidden=1"}, {"metadata": {"extra": {"hidden": 1}}}], 1):
            name = f"{number:032x}.jpg"
            self.obj[name] = b"not an image"
            p.manifest["photos"].append(dict(veto, file=name, kind="saved"))
        p.manifest["photos"].append(dict(hidden=True, file="d"*32+".jpg", kind="captured"))
        self.obj[source_files.MANIFEST] = encoded(p.manifest)
        _, images, _ = source_files.photo_inventory(p, View)
        self.assertEqual(set(images), {PHOTO})
        self.assertFalse(any(name.endswith(".jpg") for name in p.downloads))
        p.manifest.pop("visibility")
        self.obj[source_files.MANIFEST] = encoded(p.manifest)
        with self.assertRaises(ValueError):
            source_files.photo_inventory(p, View)

    def test_incomplete_inventory_is_not_available_for_download(self):
        self.photos()
        p = self.project
        with self.assertRaises(source_files.ex.Refused):
            source_files.photo_inventory(p, View)
        self.obj[SECOND] = self.obj[PHOTO]
        revision, images, _ = source_files.photo_inventory(p, View)
        self.assertEqual(set(images), {PHOTO, SECOND})
        self.assertNotIn("c" * 32 + ".jpg", p.downloads)
        source_files.fetch_photos(p, images)
        self.obj[PHOTO] = b"x" * len(self.obj[PHOTO])
        self.assertNotEqual(source_files.photo_inventory(p, View)[0], revision)
        self.assertEqual(set(dict(source_files.reusable_photos(p, p.files(None)))), {SECOND})
        source_files.discard_photos(p)
        self.assertFalse(dict(source_files.reusable_photos(p, p.files(None))))

    def test_download_checks_elapsed_time_for_withdrawal(self):
        self.photos()
        p = self.project
        names = [f"{n:032x}.jpg" for n in range(65)]
        self.obj.update({n: self.obj[PHOTO] for n in names})
        self.obj[source_files.MANIFEST] = encoded(dict(visibility="visible-only-v1", photos=[dict(kind="saved", file=n) for n in names]))
        _, images, _ = source_files.photo_inventory(p, View)
        download = p.download

        def withdraw(path, name):
            download(path, name)
            p.enrolled = False

        p.download = withdraw
        with patch.object(source_files, "monotonic", lambda: 0 if p.enrolled else 21), self.assertRaises(ValueError):
            source_files.fetch_photos(p, images, recheck=lambda: source_files.photo_inventory(p, View))
        self.assertLess(len(set(p.downloads) & set(names)), len(names))
        self.assertFalse(dict(source_files.reusable_photos(p, p.files(None))))

    def test_failed_individual_transfer_preserves_completed_photos_for_retry(self):
        self.photos()
        p = self.project
        third = "d" * 32 + ".jpg"
        self.obj[third] = self.obj[SECOND] = self.obj[PHOTO]
        files = {name: p.files(None)[name] for name in (PHOTO, SECOND, third)}
        download = p.download
        observed = []

        def flaky(path, name):
            if name == SECOND:
                observed.extend(dict(source_files.reusable_photos(p, files)))
                path.write_bytes(b"partial")
                raise OSError("private diagnostic")
            download(path, name)

        p.download = flaky
        with self.assertRaises(source_files.PhotoDownloadError) as failed:
            source_files.fetch_photos(p, files, workers=1)
        self.assertEqual(observed, [])  # Still private until the final storage check.
        self.assertEqual((failed.exception.failed, failed.exception.completed), (1, 2))
        self.assertNotIn("private diagnostic", str(failed.exception))
        saved = dict(source_files.reusable_photos(p, files))
        self.assertEqual(set(saved), {PHOTO, third})
        self.assertEqual(set((p.cache_root / "photos").iterdir()), set(saved.values()))
        p.download = download
        p.downloads.clear()
        full = source_files.fetch_photos(p, files)
        self.assertEqual(p.downloads, [SECOND])
        self.assertEqual(set(full), set(files))
        for name, path in full.items():
            self.assertEqual(path.stat().st_mode & 0o077, 0)
            self.assertEqual(path.read_bytes(), self.obj[name])

    def test_wrong_size_format_checksum_or_truncated_image_never_checkpoint(self):
        from PIL import Image
        self.photos()
        p = self.project
        png = BytesIO()
        Image.new("RGB", (12, 12), "blue").save(png, "PNG")
        names = [f"{n:032x}.jpg" for n in range(5)]
        self.obj.update(dict(zip(names, [self.obj[PHOTO]] * 3 + [png.getvalue(), self.obj[PHOTO][:20]])))
        files = {k: v for k, v in p.files(None).items() if k in names}
        # Storage still reports the expected version and length. Simulate a
        # malformed response in transit, independent of inventory freshness.
        download = p.download
        def wrong_size(path, name):
            download(path, name)
            if name == names[1]:
                path.write_bytes(path.read_bytes() + b"x")
        p.download = wrong_size
        checksums = {names[0]: sha256(self.obj[PHOTO]).hexdigest(), names[2]: "0" * 64}
        with self.assertRaises(source_files.PhotoDownloadError) as failed:
            source_files.fetch_photos(p, files, checksums=checksums)
        self.assertEqual((failed.exception.failed, failed.exception.completed), (4, 1))
        self.assertEqual(set(dict(source_files.reusable_photos(p, files))), {names[0]})
        wrong = {names[0]: "0" * 64}
        self.assertFalse(dict(source_files.reusable_photos(p, files, checksums=wrong)))
        with self.assertRaises(source_files.PhotoDownloadError):
            source_files.fetch_photos(p, {names[0]: files[names[0]]}, checksums=wrong)

    def test_changed_version_between_download_and_live_recheck_invalidates_checkpoint(self):
        self.photos()
        p = self.project
        initial = p.files(None)
        download = p.download

        def replace(path, name):
            download(path, name)
            if name == PHOTO:
                self.obj[name] = b"x" * len(self.obj[name])

        p.download = replace
        with self.assertRaises(source_files.ex.Refused):
            source_files.fetch_photos(p, {PHOTO: initial[PHOTO]})
        self.assertFalse(dict(source_files.reusable_photos(p, initial)))
        self.assertFalse(dict(source_files.reusable_photos(p, p.files(None))))

    def test_transfer_rechecks_once_for_many_fast_files(self):
        self.photos()
        p = self.project
        names = [f"{n:032x}.jpg" for n in range(70)]
        self.obj.update({n: self.obj[PHOTO] for n in names})
        files = {k: v for k, v in p.files(None).items() if k in names}
        checks = []
        with patch.object(source_files, "monotonic", lambda: 0):
            result = source_files.fetch_photos(p, files, recheck=lambda: checks.append(len(p.downloads)))
        self.assertEqual(set(result), set(files))
        self.assertEqual(checks, [70])

    def three_photos(self):
        self.photos()
        names = [PHOTO, SECOND, "d" * 32 + ".jpg"]
        self.obj.update({k: self.obj[PHOTO] for k in names})
        return {k: self.project.files(None)[k] for k in names}

    def test_async_probe_promotes_only_its_frozen_batch_before_a_failing_final_check(self):
        files = self.three_photos()
        p, clock = self.project, [0]
        probe_started, third_started = Event(), Event()
        download, hits, timings = p.download, [], {}

        def download_while_checking(path, name):
            download(path, name)
            if name == PHOTO:
                clock[0] = 13
            elif name == SECOND:
                self.assertTrue(probe_started.wait(2))
            else:
                # With a single transfer worker the second image has now
                # completed while the first check is still in flight.
                clock[0] = 16
                third_started.set()

        def verify():
            hits.append(set(dict(source_files.reusable_photos(p, files))))
            if len(hits) == 1:
                probe_started.set()
                self.assertTrue(third_started.wait(2))
                clock[0] = 17
            else:
                clock[0] = 19
                raise source_files.ex.Refused("Version changed")

        p.download = download_while_checking
        with patch.object(source_files, "monotonic", lambda: clock[0]), self.assertRaises(source_files.ex.Refused):
            source_files.fetch_photos(p, files, workers=1, recheck=verify, timings=timings)
        self.assertEqual(hits, [set(), {PHOTO}])
        self.assertEqual(set(dict(source_files.reusable_photos(p, files))), {PHOTO})
        self.assertEqual(timings["rechecks"], 2)
        self.assertEqual(timings["recheck_s"], 6)
        self.assertIn(timings["transfer_s"], (16, 17))
        self.assertEqual(timings["transfer_s"] + timings["final_recheck_s"], 19)

    def test_interrupt_before_verification_leaves_no_reusable_images(self):
        files = self.three_photos()
        p, download = self.project, self.project.download

        def interrupt(path, name):
            if name == SECOND:
                self.assertFalse(dict(source_files.reusable_photos(p, files)))
                raise KeyboardInterrupt
            download(path, name)

        p.download = interrupt
        with self.assertRaises(KeyboardInterrupt):
            source_files.fetch_photos(p, files, workers=1)
        self.assertEqual(p.downloads, [PHOTO])
        self.assertFalse(dict(source_files.reusable_photos(p, files)))
        self.assertFalse(list((p.cache_root / "photos").iterdir()))
        p.download = download

        def interrupt_check():
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            source_files.fetch_photos(p, files, recheck=interrupt_check)
        self.assertFalse(dict(source_files.reusable_photos(p, files)))

    def test_old_signed_but_unverified_photo_is_not_a_cache_hit(self):
        files = self.three_photos()
        p = self.project
        cache = p.cache_root / "photos"
        cache.mkdir(parents=True, mode=0o700)
        key = source_files._digest([p.project, str(p.owner), PHOTO, files[PHOTO]])
        old = cache / source_files._filename(p, key, sha256(self.obj[PHOTO]).hexdigest())
        old.write_bytes(self.obj[PHOTO])
        self.assertFalse(dict(source_files.reusable_photos(p, files)))
        control = source_files.ex.IMPORT
        version = p.files(None)[control]
        self.assertEqual(source_files._object_key(p, control, version),
                         source_files._digest([p.project, str(p.owner), control, version]))
        self.assertNotEqual(source_files.fetch_photos(p, files)[PHOTO], old)
        self.assertCountEqual(p.downloads, files)

    def test_stale_check_pauses_submissions_until_approved(self):
        files = self.three_photos()
        p, clock = self.project, [0]
        start, late, third = Event(), Event(), Event()
        download = p.download

        def wait_for_check(path, name):
            download(path, name)
            if name == PHOTO:
                clock[0] = 13
            elif name == SECOND:
                self.assertTrue(start.wait(2))
                clock[0] = 21
                late.set()
            else:
                third.set()

        def verify():
            if not start.is_set():
                start.set()
                self.assertTrue(late.wait(2))
                self.assertFalse(third.wait(0.1))

        p.download = wait_for_check
        with patch.object(source_files, "monotonic", lambda: clock[0]):
            saved = source_files.fetch_photos(p, files, workers=1, recheck=verify)
        self.assertTrue(third.is_set())
        self.assertEqual(set(saved), set(files))

    def test_no_transfer_for_unsafe_names_or_unversioned_files(self):
        p = self.project
        for name, version in [("../" + PHOTO, ["v1", 10]), (PHOTO, [None, 10]),
                              (PHOTO, ["v1", 0]), (PHOTO, ["v1", 5 * 1024 * 1024 + 1])]:
            with self.subTest(name=name, version=version), self.assertRaises(source_files.ex.Refused):
                source_files.fetch_photos(p, {name: version})
        self.assertFalse(p.downloads)

    def test_invalid_manifest_cannot_trigger_image_download(self):
        self.photos()
        p = self.project
        p.manifest["photos"][1]["excluded"] = True
        self.obj[source_files.MANIFEST] = encoded(p.manifest)
        with self.assertRaises(source_files.ex.Refused):
            source_files.photo_inventory(p, View)
        self.assertNotIn(PHOTO, p.downloads)


if __name__ == "__main__":
    unittest.main()
