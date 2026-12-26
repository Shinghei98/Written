"""Offline archive -> validated render -> fenced publication for the pet worker."""
import json
import plistlib
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, call, patch
from uuid import uuid4

from PIL import Image, ImageDraw
import pet_artist
import sticker_worker as worker
from test_pet_reference import capture
from test_pet_artist import encoded, generated, reading


class StickerWorker(TestCase):
    def setUp(self):
        self.ticket = uuid4()
        self.project = "a" * 20
        self.now = True
        self.active = False
        self.results = []
        self.checked = 0
        self.photo = encoded(Image.new("RGB", (512, 512), "brown"))
        self.profiles, self.files = capture("petsmart", [
            ("one","NameOne","Dog","Terrier","tan",None),
            ("two","NameTwo","Cat","Tabby","brown",self.photo),
        ])
        self.read = Mock(side_effect=self.download)
        self.db = Mock()
        self.db.execute.side_effect = self.execute
        self.transport = self.enterContext(patch.object(pet_artist, "HTTPSConnection"))
        self.conn = self.transport.return_value
        self.conn.getresponse.return_value.status = 200
        picture = Image.new("RGBA",(1024,1024))
        ImageDraw.Draw(picture).ellipse((96,96,900,900),fill="brown")
        self.conn.getresponse.return_value.read.side_effect = [
            json.dumps(x).encode() for x in (
                reading(visual_facts_only=True,one_pet=True,usable_reference=True,no_people_or_products=True),
                generated(encoded(picture)),
                reading(likeness=True, clean_cutout=True, watercolor=True,
                        abstract_style=True, readable_at_small_size=True),
            )
        ]

    @contextmanager
    def connect(self):
        self.assertFalse(self.active)
        self.active = True
        try:
            yield self.db
        finally:
            self.active = False

    def execute(self, query, args=None):
        self.assertTrue(self.active)
        if "lease_pet_art" in query:
            result = (self.ticket,self.profiles) if self.profiles is not None else None
        elif "pet_ticket_current" in query:
            self.assertEqual(args, (self.ticket,))
            self.checked += 1
            result = (self.now,)
        else:
            self.assertIn("finish_pet_art", query)
            self.assertEqual(args[0], self.ticket)
            self.results.append(args[1:])
            result = (self.now,)
        return Mock(fetchone=lambda: result)

    def download(self, project, ticket, name):
        self.assertFalse(self.active)
        self.assertEqual((project,ticket),(self.project,self.ticket))
        return self.files[name]

    def consume(self):
        return worker.pet_once(self.connect, self.project, pet_artist.PetArtist("fixture"), self.read)

    def test_portrait_through_all_three_provider_requests(self):
        calls = []
        def request(method,path,body,headers):
            self.assertFalse(self.active)
            self.assertEqual(self.checked, len(calls)+1)
            self.assertNotIn(str(self.ticket), body.decode())
            for word in ("NameOne","NameTwo","Terrier","petsmart","Cat food"):
                self.assertNotIn(word,body.decode())
            self.assertIn("Tabby",body.decode())
            calls.append(path)
        self.conn.request.side_effect = request
        self.assertTrue(self.consume())
        self.assertEqual(calls,["/v1/responses","/v1/images/edits","/v1/responses"])
        [(basis, data)] = self.results
        self.assertEqual(basis, "portrait")
        self.assertEqual(data[16:26], bytes.fromhex("00000200000002000806"))

    def test_only_description_no_archive(self):
        self.profiles = [dict(self.profiles[0],manifest=None)]
        self.assertTrue(self.consume())
        self.read.assert_not_called()
        self.assertEqual(self.results[0][0],"description")
        self.assertEqual(self.conn.request.call_args_list[1].args[1],"/v1/images/generations")

    def test_withdrawal_between_screen_and_edit(self):
        def withdraw(*args, **kwargs):
            self.now = False
        self.conn.request.side_effect = withdraw
        self.assertFalse(self.consume())
        self.assertEqual(self.conn.request.call_count, 1)
        self.assertEqual(self.results, [])

    def test_corrupt_capture_skips_all_paid_work(self):
        self.read.side_effect = lambda *_: b"bad"
        self.assertTrue(self.consume())
        self.assertEqual(self.results,[("unavailable",None)])
        self.transport.assert_not_called()

    def test_transient_error_respects_durable_backoff(self):
        self.read.side_effect = OSError("transient")
        with self.assertRaises(OSError):
            self.consume()
        self.assertEqual(self.results,[("retry",None)])
        self.transport.assert_not_called()

    def test_revoked_broker_ticket_stops_without_fallback_or_retry(self):
        self.read.side_effect = worker.ArchiveDenied()
        self.now = False
        self.assertFalse(self.consume())
        self.assertEqual(self.results, [])
        self.assertEqual(self.checked, 1)
        self.transport.assert_not_called()

    def test_current_ticket_broker_failure_uses_database_backoff(self):
        self.read.side_effect = worker.ArchiveDenied()
        with self.assertRaises(worker.ArchiveDenied):
            self.consume()
        self.assertEqual(self.results, [("retry", None)])
        self.transport.assert_not_called()

    def test_no_job_no_network(self):
        self.profiles = None
        self.assertFalse(self.consume())
        self.read.assert_not_called()
        self.transport.assert_not_called()

    def test_broker_no_redirect_or_project_key(self):
        with patch.object(worker,"HTTPSConnection") as ctor:
            response = ctor.return_value.getresponse.return_value.__enter__.return_value
            response.status = 302
            with self.assertRaises(OSError):
                worker.read_archive(self.project,self.ticket,"archive")
            self.assertEqual(ctor.call_args.args,(self.project+".supabase.co",))
            self.assertEqual(ctor.return_value.request.call_args.kwargs["headers"],
                {"x-written-ticket":str(self.ticket),"x-written-file":"archive"})
            response.status = 200
            response.read.return_value = b"data"
            self.assertEqual(worker.read_archive(self.project,self.ticket,"archive"),b"data")

    def test_standalone_queues_match_project_and_check_database_server(self):
        config = {"SUPABASE_URL": f"https://{self.project}.supabase.co/",
                  "WRITTEN_DATABASE_URL": f"host=db.{self.project}.supabase.co dbname=postgres",
                  "WRITTEN_PET_API_KEY": "pet-test", "WRITTEN_ORIGIN_API_KEY": "origin-test"}
        with (patch.dict(worker.os.environ, config, clear=True), patch("psycopg.connect") as connect,
              patch.object(worker, "check_pet_service")):
            database = connect.return_value.__enter__.return_value
            database.execute.return_value.fetchone.return_value = None
            for queue in ("pet", "origin"):
                self.assertFalse(worker.configuration(queue)())
                self.assertIn(f"private.lease_{queue}_art()", database.execute.call_args.args[0])
                self.assertEqual(connect.call_args.kwargs["sslmode"], "verify-full")
                self.assertIsNone(connect.call_args.kwargs["prepare_threshold"])
            worker.os.environ["WRITTEN_DATABASE_URL"] = (
                f"host=aws-0-us-east-1.pooler.supabase.com user=written_pet.{self.project} sslrootcert=/ca.pem")
            self.assertFalse(worker.configuration("pet")())
            self.assertEqual(connect.call_args.kwargs["sslrootcert"], "/ca.pem")
            self.assertEqual(connect.call_args.kwargs["gssencmode"], "disable")
            single = worker.os.environ["WRITTEN_DATABASE_URL"]
            worker.os.environ["WRITTEN_DATABASE_URL"] = single.replace("host=", "host=other.invalid,")
            with self.assertRaisesRegex(ValueError, "different-database-and-storage"):
                worker.configuration("pet")
            worker.os.environ["WRITTEN_DATABASE_URL"] = single
            worker.os.environ["SUPABASE_URL"] = "https://" + "b"*20 + ".supabase.co"
            with self.assertRaisesRegex(ValueError, "different-database-and-storage"):
                worker.configuration("pet")
            self.assertEqual(connect.call_count, 3)
        self.transport.assert_not_called()

    def test_no_dedicated_pet_key_leaves_mac_companion_off(self):
        with patch("origin_art_worker._key", return_value=None) as key, patch.object(worker, "consumer") as consumer:
            stop = worker.start_pet(self.connect, self.project, Mock())
            stop.set()
            key.assert_called_once_with("WRITTEN_PET_API_KEY")
            consumer.assert_not_called()

    def test_check_uses_grants_and_denied_fictional_ticket_never_leases(self):
        self.db.execute.side_effect = None
        self.db.execute.return_value.fetchone.return_value = (True,)
        service = worker.consumer("pet", self.connect, self.project, "key")
        service.artist = Mock()
        with (patch.object(worker, "read_archive", side_effect=worker.ArchiveDenied) as broker,
              patch.object(worker, "pet_once") as take):
            service.check()
            take.assert_not_called()
            sql, = self.db.execute.call_args.args
            for fn in ("lease_pet_art", "pet_ticket_current", "finish_pet_art"):
                self.assertIn("and has_function_privilege(current_user,'private." + fn, sql)
            for fn in ("lease_origin_art", "finish_origin_art", "fail_origin_art", "origin_ticket_current"):
                self.assertIn("not has_function_privilege(current_user,'private." + fn, sql)
            self.assertNotIn("select * from private.lease_pet_art()", sql)
            project, ticket, path = broker.call_args.args
            self.assertEqual(project, self.project)
            self.assertNotEqual(ticket, self.ticket)
            self.assertRegex(path, r"^chewy_orders__[A-F0-9-]{36}__manifest[.]json[.]gz$")
            self.assertTrue(service())
            self.assertEqual(service.artist.check_access.call_count, 1)
            self.assertEqual(broker.call_count, 1)
            take.assert_called_once()
            service.recheck_at = -1
            self.assertTrue(service())
            self.assertEqual(broker.call_count, 2)

    def test_origin_preflight_checks_actual_grants_and_models_without_leasing(self):
        service = worker.consumer("origin", self.connect, self.project, "fixture")
        self.db.execute.side_effect = None
        grant = self.db.execute.return_value.fetchone
        with patch("origin_art_worker.process_one") as take, patch.object(worker, "read_archive") as broker:
            grant.return_value = (False,)
            with self.assertRaises(PermissionError):
                service.check()
            self.transport.assert_not_called()
            grant.return_value = (True,)
            models = (service.artist.reader, service.artist.artist)
            self.conn.getresponse.return_value.read.side_effect = [json.dumps(dict(id=m)).encode() for m in models]
            service.check()
            for sql_call in self.db.execute.call_args_list:
                sql, = sql_call.args
                self.assertNotIn("select * from private.lease", sql)
                for fn in ("lease_origin_art", "finish_origin_art", "fail_origin_art", "origin_ticket_current"):
                    self.assertIn("and has_function_privilege(current_user,'private." + fn, sql)
                for fn in ("lease_pet_art", "pet_ticket_current", "finish_pet_art"):
                    self.assertIn("not has_function_privilege(current_user,'private." + fn, sql)
            self.assertEqual([c.args for c in self.conn.request.call_args_list],
                             [("GET", "/v1/models/" + m) for m in models])
            self.conn.getresponse.return_value.status = 403
            with self.assertRaisesRegex(pet_artist.PetArtError, "model-unavailable"):
                service.check()
            take.assert_not_called()
            broker.assert_not_called()

    def test_missing_grant_wrong_broker_or_missing_provider_blocks_live_poll(self):
        service = worker.consumer("pet", self.connect, self.project, "key")
        service.artist = Mock()
        self.db.execute.side_effect = None
        grant = self.db.execute.return_value.fetchone
        with patch.object(worker, "read_archive") as broker, patch.object(worker, "pet_once") as take:
            grant.return_value = (False,)
            with self.assertRaises(PermissionError):
                service()
            broker.assert_not_called()
            grant.return_value = (True,)
            broker.return_value = b"unexpectedly readable"
            with self.assertRaises(PermissionError):
                service()
            broker.side_effect = PermissionError("local network failure")
            with self.assertRaises(PermissionError):
                service()
            service.artist.check_access.assert_not_called()
            broker.side_effect = worker.ArchiveDenied
            service.artist.check_access.side_effect = pet_artist.PetArtError("model-unavailable")
            with self.assertRaises(pet_artist.PetArtError):
                service()
            take.assert_not_called()

    def test_next_owner_requires_fresh_check_after_provider_failure(self):
        service = worker.consumer("pet", self.connect, self.project, "key")
        with (patch.object(worker, "check_pet_service") as check,
              patch.object(worker, "pet_once", side_effect=[OSError(), True]) as take):
            with self.assertRaises(OSError):
                service()
            self.assertTrue(service())
            self.assertEqual(check.call_count, 2)
            self.assertEqual(take.call_count, 2)

    def test_mac_standalone_uses_designated_binding_no_inference_or_city_secret(self):
        with TemporaryDirectory() as tmp, patch("origin_art_worker._key") as key:
            root = Path(tmp)
            file = root / "scope.json"
            file.write_text(json.dumps(dict(project=self.project)))
            file.chmod(0o600)
            secrets = {"WRITTEN_PET_API_KEY": "dedicated",
                       "WRITTEN_PET_DATABASE_URL": "host=db." + self.project + ".supabase.co"}
            key.side_effect = secrets.__getitem__
            service = worker.configuration("pet", root)
            self.assertEqual(service.artist.key, "dedicated")
            self.assertEqual(service.project, self.project)
            secrets["WRITTEN_PET_DATABASE_URL"] = "host=db." + "z"*20 + ".supabase.co"
            with self.assertRaisesRegex(ValueError, "different-database"):
                worker.configuration("pet", root)
            file.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "invalid-pilot"):
                worker.configuration("pet", root)

    def test_available_capacity_drains_without_sleep_and_errors_back_off(self):
        for name, seconds in (("pet", 5), ("origin", 20)):
            stop = Mock()
            stop.is_set.side_effect = [False, False, False, True]
            work = Mock(side_effect=[True, False, OSError("hidden")])
            log = Mock()
            worker.run(name, work, stop, log)
            self.assertEqual([c.args for c in stop.wait.call_args_list], [(seconds,), (20,)])
            self.assertNotIn("hidden", str(log.call_args_list))

    def test_mac_service_contains_no_api_or_database_secrets(self):
        with TemporaryDirectory() as tmp, patch.dict(worker.os.environ, {
                "WRITTEN_PET_API_KEY": "test-private-key", "WRITTEN_DATABASE_URL": "test-private-login"}):
            data = worker.pet_launch_agent(Path(tmp))
            config = plistlib.loads(data)
            self.assertTrue(config["KeepAlive"])
            self.assertNotIn(b"test-private-", data)
            self.assertEqual(config["ProgramArguments"][-3:], ["pet", "--mac-pilot", str(Path(tmp).resolve())])
            self.assertNotIn("EnvironmentVariables", config)
            self.assertEqual(config["Umask"], 0o077)

    def test_isolated_pet_probe_needs_no_city_resources_or_database(self):
        import smoke_sticker_generation as smoke
        with (patch.dict(worker.os.environ, {"WRITTEN_PET_API_KEY": "key"}, clear=True),
              patch("sys.argv", ["smoke", "--only", "pet"]),
              patch.object(smoke.socket, "getaddrinfo"), patch.object(smoke, "Editions") as city,
              patch.object(smoke, "PetArtist") as artist, patch.object(smoke.os, "umask"),
              patch("psycopg.connect") as db, redirect_stdout(StringIO()) as stdout):
            smoke.main()
            self.assertIn("No model requests made", stdout.getvalue())
            city.assert_not_called()
            artist.assert_not_called()
            db.assert_not_called()


class OnDemandWorker(TestCase):
    def setUp(self):
        self.stop = worker.threading.Event()
        self.alarm = self.enterContext(patch.object(worker.signal, "alarm"))
        self.install = self.enterContext(patch.object(worker.signal, "signal"))

    def test_empty_superseded_and_limit_exit_without_wait_or_extra_claim(self):
        for values, expected in [
            ([False], (0, "no-current-job")),
            ([True, False], (1, "no-current-job")),
            ([True, True, True], (3, "limit")),
        ]:
            with self.subTest(expected=expected):
                work = Mock(side_effect=values)
                self.alarm.reset_mock()
                with patch.object(self.stop, "wait") as wait:
                    self.assertEqual(worker.drain(work, self.stop, 3), expected)
                    wait.assert_not_called()
                self.assertEqual(work.call_count, len(values))
                self.assertEqual(self.alarm.call_args_list,
                                 [call(worker.JOB_TIMEOUT), call(0)] * len(values))
                self.assertLess(worker.JOB_TIMEOUT, 15 * 60)
                self.install.assert_called_with(worker.signal.SIGALRM, self.install.return_value)

    def test_stop_during_pet_check_cannot_open_or_lease_work(self):
        service = worker.consumer("pet", Mock(), "a"*20, "key", self.stop)
        with patch.object(service, "check", side_effect=self.stop.set), patch.object(worker, "pet_once") as poll:
            self.assertEqual(worker.drain(service, self.stop, 2), (0, "stopped"))
            poll.assert_not_called()

    def test_graceful_stop_does_not_cancel_active_publication_or_claim_the_next(self):
        def publish():
            self.stop.set()
            return True
        work = Mock(side_effect=publish)
        self.assertEqual(worker.drain(work, self.stop, 4), (1, "stopped"))
        self.assertEqual(worker.drain(work, self.stop, 4), (0, "stopped"))
        work.assert_called_once()

    def test_origin_demand_change_is_clean_exit_but_provider_failure_is_not(self):
        import origin_art_worker as origin
        ticket = uuid4()
        connect = MagicMock()
        execute = connect.return_value.__enter__.return_value.execute
        execute.return_value.fetchone.side_effect = [(ticket, "St. Louis", "US", origin.STYLE), (False,)]
        with patch.object(origin.Illustrator, "_post") as provider:
            service = worker.consumer("origin", connect, "a"*20, "key")
            self.assertEqual(worker.drain(service, self.stop, 2), (0, "no-current-job"))
            provider.assert_not_called()
            self.assertEqual(execute.call_args_list, [
                call("select * from private.lease_origin_art()"),
                call("select private.origin_ticket_current(%s)", (ticket,)),
                call("select private.fail_origin_art(%s)", (ticket,)),
            ])
        with patch.object(origin, "process_one", side_effect=origin.ArtError("missing-art")) as poll:
            service = worker.consumer("origin", Mock(), "a"*20, "key")
            with self.assertRaises(origin.ArtError):
                worker.drain(service, self.stop, 2)
            poll.assert_called_once()

    def test_deadline_restores_handler_and_does_not_replay(self):
        def expire():
            self.install.call_args.args[1](worker.signal.SIGALRM, None)
        work = Mock(side_effect=expire)
        with self.assertRaises(TimeoutError):
            worker.drain(work, self.stop, 2)
        work.assert_called_once()
        self.alarm.assert_called_with(0)
        self.install.assert_called_with(worker.signal.SIGALRM, self.install.return_value)

    def test_both_bounded_commands_and_non_sensitive_failures(self):
        self.enterContext(patch.object(worker.os, "umask"))
        setup = self.enterContext(patch.object(worker, "configuration"))
        for lane in ("pet", "origin"):
            for args in (["--once"], ["--drain", "2"]):
                with patch("sys.argv", ["worker", lane, *args]), redirect_stdout(StringIO()) as output:
                    setup.return_value = Mock(side_effect=[True, False])
                    worker.main()
                    if args == ["--once"]:
                        self.assertEqual(output.getvalue(), "Job closed\n")
                        setup.return_value.assert_called_once()
                    else:
                        self.assertEqual(json.loads(output.getvalue()),
                                         dict(queue=lane, closed=1, reason="no-current-job"))
                    setup.return_value = Mock(side_effect=RuntimeError("private-data"))
                    with self.assertRaises(SystemExit) as failure:
                        worker.main()
                    self.assertNotIn("private-data", output.getvalue() + str(failure.exception))
                    setup.return_value.assert_called_once()

    def test_checks_never_drain_or_poll(self):
        with patch.object(worker.os, "umask"), patch.object(worker.signal, "signal"):
            for lane in ("origin", "pet"):
                with (patch.object(worker, "configuration") as setup, patch("sys.argv", ["worker", lane, "--check"]),
                      redirect_stdout(StringIO()) as output):
                    worker.main()
                    setup.return_value.check.assert_called_once_with()
                    setup.return_value.assert_not_called()
                    self.assertIn("No jobs or images requested", output.getvalue())
                    self.assertEqual("broker" in output.getvalue(), lane == "pet")

    def test_invalid_or_conflicting_budget_does_not_connect(self):
        with patch.object(worker, "configuration") as setup, redirect_stderr(StringIO()):
            for args in (["--drain", "0"], ["--drain", "17"], ["--drain", "2", "--once"],
                         ["--drain", "2", "--check"]):
                with patch("sys.argv", ["worker", "pet", *args]), self.assertRaises(SystemExit):
                    worker.main()
            setup.assert_not_called()
