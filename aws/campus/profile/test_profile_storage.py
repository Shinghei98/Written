"""AWS archive client tests. All sockets are mocked and CLI login is forbidden."""
import base64
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from profile_storage import OBJECT_LIMIT, ProfileStorage, StorageFailure


REF = "z" * 20
PHOTO = "e" * 32 + ".jpg"


def anon(ref=REF, role="anon"):
    claims = json.dumps({"ref": ref, "role": role}).encode()
    return "header." + base64.urlsafe_b64encode(claims).decode().rstrip("=") + ".signature"


def reply(status=200, data=b"bytes", checksum=None, size=None, retry="0"):
    response = MagicMock()
    response.__enter__.return_value = response
    response.status = status
    response.length = len(data) if size is None else size
    response.read.return_value = data
    response.getheader.side_effect = {
        "x-written-sha256": checksum or sha256(data).hexdigest(), "Retry-After": retry
    }.get
    return response


class ArchiveClient(TestCase):
    def setUp(self):
        self.enterContext(patch("private_storage._project_key", side_effect=AssertionError("Local key discovery")))
        self.https = self.enterContext(patch("private_storage.HTTPSConnection"))
        self.socket = self.https.return_value
        self.socket.getresponse.side_effect = reply
        self.owner, self.ticket = uuid4(), uuid4()
        self.reader = ProfileStorage(REF, self.owner, self.ticket, anon())
        self.root = f"{self.owner}/{uuid4()}"
        self.reader.bind(self.root)

    def test_worker_uses_only_broker_and_pins_folder_and_version(self):
        self.reader.prepare_login()
        self.assertEqual(self.reader.read(PHOTO, "v1"), b"bytes")
        self.assertEqual(self.https.call_args.args, (REF + ".supabase.co",))
        method, path = self.socket.request.call_args.args
        self.assertEqual((method, path), ("POST", "/functions/v1/profile-archive"))
        h = self.socket.request.call_args.kwargs["headers"]
        self.assertEqual(h["x-written-scope"], sha256(f"{self.root}/{PHOTO}".encode()).hexdigest())
        self.assertEqual(h["x-written-version"], sha256(b"v1").hexdigest())
        self.assertEqual(h["x-written-file"], PHOTO)
        self.assertEqual(h["x-written-ticket"], str(self.ticket))
        self.assertEqual(h["Authorization"], "Bearer " + anon())
        with self.assertRaises(StorageFailure):
            self.reader.bind(str(self.owner))
        self.reader.release()
        with self.assertRaises(StorageFailure):
            self.reader.read(PHOTO)
        self.socket.request.assert_called_once()

    def test_scope_fails_before_network_access(self):
        for key in ("sb_secret_invalid", anon(role="service_role"), anon("other"),
                    "a.b.c", "sb_publishable_invalid\r\nInjected: invalid"):
            with self.assertRaises(StorageFailure):
                ProfileStorage(REF, self.owner, self.ticket, key)
        with self.assertRaises(StorageFailure):
            ProfileStorage(REF, self.owner, UUID(int=0), anon())
        for filename in (PHOTO + "\r\n", "../" + PHOTO, PHOTO.upper(), "manifest.json",
                         "manifest-" + "f" * 64 + ".json", "recall-consent.json#"):
            with self.assertRaises(StorageFailure):
                self.reader.read(filename)
        self.https.assert_not_called()

    def test_published_key_is_never_sent_as_bearer(self):
        key = "sb_publishable_" + "x" * 22
        reader = ProfileStorage(REF, self.owner, self.ticket, key)
        reader.bind(str(self.owner))
        reader.read("internal-import.json")
        h = self.socket.request.call_args.kwargs["headers"]
        self.assertEqual(h["apikey"], key)
        self.assertNotIn("Authorization", h)

    def test_student_tickets_only_reach_the_student_broker(self):
        key = "sb_publishable_" + "x" * 22
        with self.assertRaisesRegex(StorageFailure, "publishable-key-required"):
            ProfileStorage(REF, self.owner, self.ticket, anon(), student=True)
        with self.assertRaises(StorageFailure):
            ProfileStorage(REF, self.owner, self.ticket, key, student="false")
        reader = ProfileStorage(REF, self.owner, self.ticket, key, student=True)
        reader.bind(self.root)
        for name, version in [(PHOTO, None), ("recall-consent.json", "v1")]:
            with self.assertRaisesRegex(StorageFailure, "student-object-scope"):
                reader.read(name, version)
        self.https.assert_not_called()
        self.socket.getresponse.side_effect = [reply(), reply(502), reply(403)]
        self.assertEqual(reader.read("internal-import.json", "v1"), b"bytes")
        with patch("profile_storage.time.sleep"), self.assertRaisesRegex(StorageFailure, "http-403"):
            reader.read(PHOTO, "v2")
        self.assertEqual(self.socket.request.call_count, 3)
        for call in self.socket.request.call_args_list:
            self.assertEqual(call.args, ("POST", "/functions/v1/student-profile-archive"))
            self.assertNotIn("Authorization", call.kwargs["headers"])
            self.assertEqual(call.kwargs["headers"]["apikey"], key)
            self.assertTrue(call.kwargs["headers"]["x-written-version"])

    def test_single_lease_supports_concurrent_downloads(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(list(pool.map(self.reader.read, [PHOTO] * 24)), [b"bytes"] * 24)
        self.assertLessEqual(self.https.call_count, 4)
        self.assertEqual(self.reader.stats["photo_ok"], 24)

    def test_redirect_or_denied_never_retries(self):
        for code in (302, 401, 403, 404):
            response = reply(code)
            self.socket.getresponse.side_effect = [response]
            with self.assertRaisesRegex(StorageFailure, f"^http-{code}$"):
                self.reader.read(PHOTO)
            response.read.assert_not_called()

    def test_transient_failure_rechecks_ticket_and_limits_backoff(self):
        self.socket.getresponse.side_effect = [reply(429), reply(503), reply(403)]
        with self.assertRaisesRegex(StorageFailure, "http-403"):
            self.reader.read(PHOTO)
        self.assertEqual(self.socket.request.call_count, 3)
        self.socket.getresponse.side_effect = [reply(429, retry="600")]
        with self.assertRaisesRegex(StorageFailure, "http-429"):
            self.reader.read(PHOTO)
        self.assertEqual(self.socket.request.call_count, 4)

    def test_rejects_bad_response(self):
        for file, response in (("recall-consent.json", reply(size=65537)),
                               (PHOTO, reply(size=OBJECT_LIMIT + 1)), (PHOTO, reply(size=300)),
                               (PHOTO, reply(checksum="bad")), (PHOTO, reply(data=b""))):
            self.socket.getresponse.side_effect = [response]
            with self.assertRaises(StorageFailure):
                self.reader.read(file)
