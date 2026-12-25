"""Isolated traffic tests. No real keys, database or network."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from uuid import uuid4

from PIL import Image

import personality_worker as worker
import private_storage as storage


PHOTO = "f"*32+".jpg"
OTHER = "a"*32+".jpg"


def response(status=200, body=b"content", length=None, after=None):
    r = MagicMock(status=status, length=len(body) if length is None else length)
    r.__enter__.return_value = r
    r.read.return_value = body
    r.getheader.return_value = after
    return r


class StorageTest(unittest.TestCase):
    def setUp(self):
        self.reader = storage.PrivateStorage("x"*20, uuid4())
        self.reader.bind(str(self.reader.owner))
        self.auth = self.start(patch.object(storage, "_project_key", return_value="sb_secret_fake"))
        self.https = self.start(patch.object(storage, "HTTPSConnection"))
        self.socket = self.https.return_value
        self.socket.getresponse.side_effect = lambda: response()

    def start(self, target):
        self.addCleanup(target.stop)
        return target.start()

    def test_persistent_socket_and_single_login_for_many_downloads(self):
        self.reader.read("manifest.json")
        self.reader.read(PHOTO)
        self.assertEqual(self.https.call_count, 1)
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(len(list(pool.map(self.reader.read, [PHOTO]*125))),125)
        self.assertLessEqual(self.https.call_count, 9)
        self.auth.assert_called_once()
        self.assertEqual(self.reader.stats["photo_ok"],126)
        self.assertEqual(self.reader.stats["control_ok"],1)
        args = self.socket.request.call_args
        self.assertEqual(args.args[0],"GET")
        self.assertNotIn("Authorization",args.kwargs["headers"])
        self.assertNotIn("sb_secret",args.args[1])
        self.assertTrue(args.args[1].startswith(self.reader.prefix+PHOTO+"?fresh="))

    def test_bad_path_rejected_before_login(self):
        for name in ("", "../manifest.json", "x.jpg", "https://other.invalid", PHOTO + "?x=y"):
            with self.assertRaises(storage.StorageFailure):
                self.reader.read(name)
        self.auth.assert_not_called()
        self.https.assert_not_called()

    def test_downloads_are_pinned_to_one_owners_current_folder(self):
        owner = uuid4()
        reader = storage.PrivateStorage("x"*20, owner)
        with self.assertRaisesRegex(storage.StorageFailure, "unbound"):
            reader.read(PHOTO)
        for root in (str(uuid4()), f"{owner}/../", f"{owner}/{uuid4()}/old", f"{uuid4()}/{uuid4()}"):
            with self.assertRaisesRegex(storage.StorageFailure, "scope"):
                reader.bind(root)
        self.https.assert_not_called()
        root = f"{owner}/{uuid4()}"
        reader.bind(root)
        reader.read(PHOTO)
        path = self.socket.request.call_args.args[1].partition("?")[0]
        self.assertEqual(path, f"/storage/v1/object/authenticated/library-photos/{root}/{PHOTO}")
        for replacement in (str(owner), f"{owner}/{uuid4()}"):
            with self.assertRaisesRegex(storage.StorageFailure, "generation-changed"):
                reader.bind(replacement)
        reader.release()
        reader.bind(replacement)
        reader.read(PHOTO)
        self.assertIn(f"/{replacement}/", self.socket.request.call_args.args[1])

    def test_incomplete_and_transient_requests_retried(self):
        self.socket.getresponse.side_effect = [response(length=100), ConnectionResetError(),
                                               response(503), response()]
        with patch.object(storage.time,"sleep") as sleep:
            self.assertEqual(self.reader.read(PHOTO),b"content")
            self.assertEqual(sleep.call_count,3)
        self.assertEqual(self.reader.stats["photo_retries"],3)
        self.auth.assert_called_once()

    def test_never_follow_redirects_or_retry_missing_objects(self):
        for status in (301, 302, 307, 404):
            self.socket.getresponse.side_effect = [response(status,b"do not log")]
            with self.assertRaisesRegex(storage.StorageFailure,f"^http-{status}$"):
                self.reader.read(PHOTO)
        self.assertEqual(self.reader.stats["photo_attempts"],4)
        self.assertEqual(self.reader.stats["photo_failed"],4)

    def test_throttle_retries_only_this_object_and_honors_retry_after(self):
        self.socket.getresponse.side_effect = [response(429,after="3"),response()]
        clock = [10]
        with patch.object(storage.time,"monotonic",side_effect=lambda:clock[0]), \
             patch.object(storage.time,"sleep",side_effect=lambda s:clock.__setitem__(0,clock[0]+s)):
            self.assertEqual(self.reader.read(PHOTO),b"content")
            self.assertEqual(clock[0],13)
        self.assertEqual(self.reader.stats["photo_retries"],1)
        self.auth.assert_called_once()

    def test_failures_are_bounded(self):
        self.socket.getresponse.side_effect = [response(502)]*4
        with patch.object(storage.time,"sleep"), self.assertRaisesRegex(storage.StorageFailure,"http-502"):
            self.reader.read(PHOTO)
        self.assertEqual(self.reader.stats["photo_attempts"],4)
        self.assertEqual(self.reader.stats["photo_failed"],1)

    def test_retry_reuses_verified_downloads_and_ignores_orphans(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            p = MagicMock(root=root, owner=uuid4(), project="x"*20, cache_root=root/"cache",
                          cache_secret=b"key"*12)
            p.connection.return_value = nullcontext(None)
            p.pending.return_value = job = {"revision":"abc"}
            stream = BytesIO()
            Image.new("RGB",(5,5)).save(stream,format="JPEG")
            jpeg = stream.getvalue()
            orphan = "c"*32+".jpg"
            manifest = json.dumps({"visibility":"visible-only-v1", "photos":[{"file":n} for n in (PHOTO,OTHER)]}).encode()
            files = {worker.source_files.MANIFEST:["m",len(manifest)], PHOTO:["one",len(jpeg)],
                     OTHER:["two",len(jpeg)], orphan:["orphan",len(jpeg)]}
            p.files.return_value = files
            p.check_transfer.return_value = files
            requests = []
            def download(path,name):
                requests.append(name)
                if name == OTHER and requests.count(OTHER)==1:
                    raise storage.StorageFailure("http-502")
                worker.ex._save(path,manifest if name==worker.source_files.MANIFEST else jpeg)
            p.download = download
            selected = {n:files[n] for n in (PHOTO,OTHER)}
            with patch.object(worker.Live,"ready",return_value={"photos","chatgpt"}), \
                 patch.object(worker.source_files,"_images",return_value=selected):
                with self.assertRaises(worker.source_files.PhotoDownloadError):
                    worker.objects_for(p,root,job,files)
                self.assertFalse((root/"anchor.json").exists())
                worker.objects_for(p,root,job,files)
            self.assertEqual(requests.count(PHOTO),1)
            self.assertEqual(requests.count(OTHER),2)
            self.assertNotIn(orphan,requests)
            self.assertEqual((root/"objects"/OTHER).read_bytes(),jpeg)
            self.assertEqual((root/"objects"/PHOTO).read_bytes(),jpeg)
