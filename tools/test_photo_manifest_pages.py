"""Offline paged photo metadata checks. All objects are synthetic."""
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from photo_verification import Snapshot
import source_files
import private_storage as storage
from test_source_files import AT, Local, OTHER, PHOTO, SECOND, View, encoded


def package(*groups):
    objects, pages = {}, []
    for group in groups:
        body = encoded(group)
        name = "manifest-" + sha256(body).hexdigest() + ".json"
        objects[name] = body
        pages.append(dict(file=name, count=len(group)))
    root = dict(schema=storage.MANIFEST_SCHEMA, visibility="visible-only-v1", pages=pages, count=sum(map(len, groups)),
                written_at=AT, photos_still_to_upload=1)
    return root, objects


class PhotoManifestTests(unittest.TestCase):
    def test_unlimited_legacy_and_paged_metadata(self):
        rows = [dict(file=f"{n:032x}.jpg", kind="saved", place="x"*3600) for n in range(1501)]
        root, objects = package(*(rows[i:i+500] for i in range(0, len(rows), 500)))
        self.assertTrue(all(len(data) < storage.OBJECT_LIMIT for data in objects.values()))
        self.assertEqual(storage.manifest_pages(encoded(root)), list(objects))
        flat = storage.expand_manifest(encoded(root), objects.__getitem__)
        self.assertGreater(len(flat), storage.OBJECT_LIMIT)
        self.assertEqual(json.loads(flat), dict(photos=rows, count=1501, visibility="visible-only-v1",
                                                written_at=AT, photos_still_to_upload=1))
        self.assertEqual(storage.manifest_pages(flat), [])
        self.assertIs(storage.expand_manifest(flat, self.fail), flat)

    def test_invalid_references_rejected_before_any_read(self):
        root, _ = package([dict(file=PHOTO)])
        ref, = root["pages"]
        for change in [dict(count=2), dict(photos=[]), dict(pages=[ref, ref], count=2),
                       dict(pages=[dict(ref, file="../" + ref["file"])]),
                       dict(pages=[dict(ref, count=501)], count=501),
                       dict(pages=[dict(ref, count=True)]), dict(schema="unknown")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                storage.expand_manifest(encoded(dict(root, **change)), self.fail)

    def test_invalid_page_contents_rejected(self):
        root, objects = package([dict(file=PHOTO)])
        with self.assertRaises(ValueError):
            storage.expand_manifest(encoded(root), lambda _: encoded([dict(file=SECOND)]))
        root["count"] = root["pages"][0]["count"] = 2
        with self.assertRaises(ValueError):
            storage.expand_manifest(encoded(root), objects.__getitem__)

    def test_wrong_owner_and_excluded_index_cannot_trigger_page_get(self):
        with TemporaryDirectory() as tmp:
            p = Local(Path(tmp))
            root, pages = package([dict(file=PHOTO, kind="saved")])
            p.objects.update(pages)
            for attrs in (dict(owner_id=OTHER), dict(excluded=True), dict(synthetic=True), dict(visibility=None)):
                with self.subTest(attrs=attrs), self.assertRaises(ValueError):
                    source_files._manifest_controls(p, p.files(None), encoded(dict(root, **attrs)))
            self.assertFalse(p.downloads)

    def test_current_root_only_with_progressive_arrivals(self):
        with TemporaryDirectory() as tmp:
            p = Local(Path(tmp))
            p.cache_root.mkdir()
            p.links[0]["source"] = "photos"
            root, pages = package([dict(file=PHOTO, kind="saved")], [dict(file=SECOND, kind="saved")])
            _, stale = package([dict(file="c"*32 + ".jpg")])
            p.objects.update({source_files.MANIFEST: encoded(root), PHOTO: b"one", **pages, **stale})
            p.verifier = MagicMock(connections=1)
            p.verifier.read.side_effect = lambda: Snapshot(p.owner, p.files(None), True, p.links, [], [])
            def available():
                with source_files._source_snapshot(p) as db:
                    return set(source_files._images(source_files._view(p, View, db), p.owner))
            self.assertEqual(available(), {PHOTO})
            p.objects[SECOND] = b"two"
            self.assertEqual(available(), {PHOTO, SECOND})
            self.assertCountEqual(p.downloads, [source_files.ex.IMPORT, source_files.MANIFEST, *pages])
            del p.objects[next(iter(pages))]
            with self.assertRaises(source_files.ex.Refused):
                available()
            source_files.discard_photos(p)
            self.assertFalse(list((p.cache_root/"control").glob("manifest*")))

    def test_changed_root_during_get_leaves_no_trusted_page(self):
        with TemporaryDirectory() as tmp:
            p = Local(Path(tmp))
            root, pages = package([dict(file=PHOTO, kind="saved")])
            raw = encoded(root)
            p.objects.update({source_files.MANIFEST: raw, **pages})
            inventory = p.files(None)
            original = p.download
            def download(path, name):
                original(path, name)
                p.objects[source_files.MANIFEST] = encoded(dict(photos=[]))
            p.download = download
            with self.assertRaises(source_files.ex.Refused):
                source_files._manifest_controls(p, inventory, raw)
            self.assertFalse(any(path.is_file() for path in p.cache_root.rglob("*")))

    def test_unavailable_page_blocks_the_complete_inventory(self):
        with TemporaryDirectory() as tmp:
            p = Local(Path(tmp))
            p.links.append(dict(p.links[0], source="photos"))
            root, pages = package([dict(file=PHOTO, kind="saved")])
            p.objects.update({source_files.MANIFEST: encoded(root), PHOTO: b"one", **pages})
            original = p.download
            def unavailable(path, name):
                if name in pages:
                    raise storage.StorageFailure("http-503")
                original(path, name)
            p.download = unavailable
            with self.assertRaises(source_files.ex.Refused):
                source_files.photo_inventory(p, View)
            p.download = original
            p.objects[source_files.MANIFEST] = encoded(dict(root, photos_still_to_upload=0))
            self.assertEqual(set(source_files.photo_inventory(p, View)[1]), {PHOTO})

    def test_authenticated_page_transport_rejects_wrong_content(self):
        with TemporaryDirectory() as tmp:
            p = Local(Path(tmp))
            _, pages = package([dict(file=PHOTO, kind="saved")])
            name, = pages
            with patch.object(storage, "_project_key", return_value="sb_secret_fake"), \
                 patch.object(storage, "HTTPSConnection") as https:
                reader = storage.PrivateStorage(p.project, p.owner)
                reader.bind(str(p.owner))
                reply = https.return_value.getresponse.return_value.__enter__.return_value
                reply.status, reply.length = 200, len(pages[name])
                reply.read.return_value = pages[name]
                self.assertEqual(reader.read(name), pages[name])
                self.assertTrue(https.return_value.request.call_args.args[1].startswith(reader.prefix+name+"?"))
                reply.read.return_value = b"x"*reply.length
                with self.assertRaisesRegex(storage.StorageFailure, "^page-digest$"):
                    reader.read(name)
