"""Offline RPC → actual worker → authenticated readback. Never accept a database URL."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from subprocess import PIPE, Popen, run
import sys
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb
from bedrock_provider import BedrockProvider, BedrockError
import campus_profile
import profile_store
import profile_worker as worker

HERE = Path(__file__).resolve().parent
DEFAULT, US = "campus-v1", "campus-us-sol61"
MODELS = {DEFAULT: "gpt-6.2-sol", US: "gpt-6.1-sol"}

CATALOGUE = """
            create schema ontology;
            create schema semantic_private;
            create table ontology.versions(id int,status text);
            create table ontology.concepts(id int,retired_at timestamptz,concept_key text);
            create table ontology.concept_revisions(concept_id int,ontology_version_id int,
                concept_kind text,preferred_label text,status text);
            create table ontology.concept_edges(subject_concept_id int,object_concept_id int,
                ontology_version_id int,predicate_key text,status text);
            create table ontology.concept_labels(concept_id int,ontology_version_id int,label text,status text);
            create table semantic_private.presumed_terms(id int, family text,promoted_concept_id int,
                english_label text,original_label text,canonical_term_id int,excluded_reason text,person_subtype text);
            create table semantic_private.person_category_support(term_id int,category text,support int);
            insert into ontology.versions values (1,'published');
            insert into ontology.concepts values (1,null,'creator');
            insert into ontology.concept_revisions values(1,1,'creator','Example Composer','active');
            insert into semantic_private.presumed_terms values(1,'person',1,'Example Composer',null,null,null,'composer');
        """

# This bridge exists only inside the test process. Run each worker call with
# the restricted role, with no transaction shared across calls.
NODE = """
import {createInterface} from "node:readline";
import {pathToFileURL} from "node:url";
const {PGlite} = await import(pathToFileURL(process.argv[1]).href);
const db = new PGlite();
for await (const line of createInterface({input:process.stdin})) {
    const {sql, args, limited} = JSON.parse(line);
    try {
        if (limited) await db.exec('set role written_profile_worker');
        const rows = args == null ? (await db.exec(sql)).at(-1)?.rows : (await db.query(sql,args)).rows;
        console.log(JSON.stringify({rows:rows || []}));
    } catch (e) {
        await db.exec('rollback');
        console.log(JSON.stringify({error:e.message, context:e.where}));
    } finally {
        if (limited) await db.exec('reset role');
    }
}
await db.close();
"""


class Query:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return [tuple(r.values()) for r in self.rows]


class Route(TestCase):
    def test_transport_selects_only_explicit_pipelines(self):
        args = ("x"*20, "aws-0-us-east-1.pooler.supabase.com", "fixture")
        with patch.object(profile_store.psycopg, "connect") as open_db:
            for bad in [None, "", "regional", "campus-us-sol62"]:
                with self.assertRaisesRegex(ValueError, "profile-pipeline"), profile_store.connect(
                        *args, pipeline=bad):
                    self.fail()
            open_db.assert_not_called()
            db = open_db.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = (True,)
            db.execute.return_value.fetchall.return_value = [(None,)]
            student_mode = "campus-us-sol-breadth"
            with patch.dict(os.environ, WRITTEN_STUDENT_LUNA_WORKERS="4"):
                with profile_store.connect(*args, pipeline=student_mode):
                    self.assertIn("luna_send:", db.execute.call_args.args[0])
                    self.assertIn("student_private.campus_profile_guard", db.execute.call_args.args[0])
                with profile_store.connect(*args):
                    self.assertNotIn("luna_send:", db.execute.call_args.args[0])
            with profile_store.connect(*args, pipeline=student_mode) as student:
                self.assertEqual(open_db.call_args.kwargs["user"], "written_student_job." + args[0])
                self.assertIn("written_student_worker", db.execute.call_args.args[0])
                self.assertIn("not pg_has_role(current_user,'written_profile_worker'", db.execute.call_args.args[0])
                self.assertIn("student_private.sol_preview(uuid,jsonb)", db.execute.call_args.args[0])
                self.assertIsNone(student.sol_preview("ticket", {"deck": {}, "keys": {}}))
                self.assertEqual(db.execute.call_args.args[0], "select student_private.sol_preview(%s,%s::jsonb)")
                self.assertIsNone(student.take())
                db.execute.assert_called_with("select student_private.campus_profile_take(%s)", (student_mode,))
            db.execute.return_value.fetchone.return_value = (None,)
            with self.assertRaises(PermissionError), profile_store.connect(*args, pipeline=student_mode):
                self.fail("Student worker admitted without the streaming overlay")
            db.execute.return_value.fetchone.return_value = (True,)
            for options, route in [({}, DEFAULT), (dict(pipeline=US), US)]:
                with profile_store.connect(*args, **options) as store:
                    self.assertNotIn("sol_preview", db.execute.call_args.args[0])
                    with self.assertRaises(PermissionError):
                        store.sol_preview("ticket", {})
                    self.assertIsNone(store.take())
                    db.execute.assert_called_with("select private.campus_profile_take(%s)", (route,))
            db.execute.return_value.fetchall.return_value = [(dict(data=dict(pipeline=DEFAULT)),)]
            with profile_store.connect(*args, pipeline=US) as store, self.assertRaises(PermissionError):
                store.take()

    @skipUnless(os.environ.get("WRITTEN_PGLITE"), "set WRITTEN_PGLITE to the PGlite dist/index.js")
    def test_us_role_through_sealed_claims_in_a_fresh_process(self):
        # The model is fixed on import. Re-run only the publication checks under
        # the isolated route, without copying any provider or database credentials.
        env = {k: os.environ[k] for k in ("PATH", "TMPDIR", "WRITTEN_PGLITE") if k in os.environ}
        env.update(PYTHONPATH=os.pathsep.join(sys.path), AWS_EXECUTION_ENV="AWS_ECS_FARGATE",
                   AWS_REGION="us-east-1", WRITTEN_PROFILE_MODE=US)
        result = run([sys.executable, "-B", "-m", "unittest",
                      "test_profile_job.Import.test_500_photos_use_twenty_batches_then_one_global_investigation",
                      "test_profile_contract.Contract.test_worker_to_memories",
                      "test_profile_contract.Contract.test_frozen_photo_to_memories_excludes_late_arrival",
                      "test_profile_contract.Contract.test_wrong_model_cannot_be_published"],
                     env=env, stdout=PIPE, stderr=PIPE, text=True, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr)


@skipUnless(os.environ.get("WRITTEN_PGLITE"), "set WRITTEN_PGLITE to the PGlite dist/index.js")
class ProfileFixture(TestCase):
    @classmethod
    def setUpClass(cls):
        import test_fixture
        cls.fixture = test_fixture
        cls.node = Popen(["node", "--input-type=module", "-e", NODE, os.environ["WRITTEN_PGLITE"]],
                         stdin=PIPE, stdout=PIPE, text=True)
        cls.addClassCleanup(cls.close)
        cls.sql(test_fixture.bootstrap_sql())
        cls.sql((HERE/"profile.sql").read_text())
        cls.sql((HERE/"archive.sql").read_text())
        cls.sql(CATALOGUE)
        cls.sql((HERE/"catalogue.sql").read_text())

    @classmethod
    def close(cls):
        cls.node.stdin.close()
        cls.node.wait(timeout=10)
        cls.node.stdout.close()

    @classmethod
    def sql(cls, query, args=None, limited=False):
        cls.node.stdin.write(json.dumps(dict(sql=query, args=args, limited=limited))+"\n")
        cls.node.stdin.flush()
        reply = json.loads(cls.node.stdout.readline())
        if "error" in reply:
            raise RuntimeError(reply)
        return reply["rows"]

    def execute(self, query, args):
        values = [str(a) if isinstance(a, UUID) else a.obj if isinstance(a, Jsonb) else a for a in args]
        for i in range(len(values)):
            query = query.replace("%s", "$"+str(i+1), 1)
        return Query(self.sql(query, values, limited=True))

    def setUp(self):
        self.owner, self.batch = str(uuid4()), str(uuid4())
        self.sql(self.fixture.seed_sql(self.owner, self.batch))
        self.addCleanup(self.sql, f"delete from private.campus_profile_runs where user_id='{self.owner}'")
        self.pipeline = os.environ.get("WRITTEN_PROFILE_MODE", DEFAULT)
        self.store = profile_store.Store(self, pipeline=self.pipeline)
        self.assertIsNone(self.store.take())
        self.sql(f"""
            update private.personality_jobs set ready_at=now() where user_id='{self.owner}';
            insert into private.campus_profile_runs(user_id,import_id,revision,sources,authorized_until,
                                                      pipeline,call_limit)
                select user_id,import_id,revision,array['amazon','chatgpt','chewy'],
                       now()+interval '1 hour','{self.pipeline}',1
                  from private.personality_jobs where user_id='{self.owner}';
        """)
        self.archive = Mock()
        self.archive.read.return_value = self.fixture.consent_bytes(self.owner)
        self.send = Mock(side_effect=campus_profile._fixture)
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("live network")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("external process")))
        self.enterContext(redirect_stdout(StringIO()))

    def process(self):
        return worker.run_once(self.store, lambda owner, ticket: self.archive, check=lambda **kw: None,
                               provider_factory=lambda verify: BedrockProvider(verify=verify, send=self.send))

    def state(self):
        return self.sql(f"""select state,calls,ticket is null as retired,
            completed_at is not null as done from private.campus_profile_runs join private.personality_jobs
            using(user_id) where user_id='{self.owner}'""")[0]


class Contract(ProfileFixture):
    def test_worker_to_memories(self):
        result = self.process()
        self.assertEqual(result["status"], "complete")
        self.assertEqual((result["claims"], result["questions"]), (1, 1))
        self.assertEqual(self.send.call_count, 1)
        expected = MODELS[self.pipeline]
        target = ("us." if self.pipeline == US else "") + "openai." + expected
        self.assertEqual(json.loads(self.send.call_args.args[0])["model"], target)
        saved, = self.sql(f"""select c.model, q.provenance->>'model' as investigator
            from private.personality_claims c join private.personality_questions q using(user_id)
            where c.user_id='{self.owner}'""")
        self.assertEqual(saved, dict(model=expected, investigator=expected))
        self.archive.release.assert_called_once()
        self.assertEqual(self.state(), dict(state="complete", calls=1, retired=True, done=True))
        self.assertEqual(self.process(), {"status":"idle"})
        self.assertEqual(self.send.call_count, 1)
        def review(owner):
            return self.sql(f"""set role authenticated;
                    select set_config('request.jwt.claim.sub','{owner}',false);
                    select payload from api.personality_claim_review('{self.batch}')""")
        try:
            report, = review(self.owner)
            self.assertTrue(report["payload"]["ready"])
            self.assertIn("playing chess", str(report["payload"]["items"]))
            self.assertFalse(any(row["payload"]["ready"] for row in review(uuid4())))
        finally:
            self.sql("reset role")

    def test_frozen_photo_to_memories_excludes_late_arrival(self):
        from test_profile_job import snapshot, respond
        self.enterContext(patch.object(worker.profile_job.prep.shutil, "which", return_value=None))
        data, photos = snapshot(2)
        # Add a photo source before requesting this synthetic analysis. Freeze one
        # of two uploaded objects through the actual 0544 client contract.
        photos.files.pop("internal-import.json")
        manifest = dict(data["manifest"], photos=data["manifest"]["photos"][:1], count=1)
        upload = []
        for name, (version, size) in photos.files.items():
            upload.append(f"""insert into storage.objects(bucket_id,name,owner_id,version,metadata)
                values ('library-photos',private.import_storage_root('{self.owner}')||'/{name}',
                     '{self.owner}','{version}',jsonb_build_object('size',{size}));""")
        self.sql(f"""
            delete from private.personality_jobs where user_id='{self.owner}';
            insert into public.source_connections(user_id,source,record_count,last_distilled_at)
                values('{self.owner}','photos',1,now());
            {upload[0]}
            begin;
            select set_config('request.jwt.claim.sub','{self.owner}',true);
            set local role authenticated;
            do $$ begin
              if api.request_personality_analysis('{self.batch}','{json.dumps(manifest)}'::jsonb) is not true
              then raise exception 'missing cutoff'; end if;
            end $$;
            commit;
            {upload[1]}
            update private.personality_jobs set ready_at=now() where user_id='{self.owner}';
            insert into private.campus_profile_runs(user_id,import_id,revision,sources,authorized_until,
                                                      pipeline,call_limit)
                select user_id,import_id,revision,array['amazon','chatgpt','chewy','photos'],
                       now()+interval '1 hour','{self.pipeline}',2
                  from private.personality_jobs where user_id='{self.owner}';
        """)
        selected, late = list(photos.files)
        def read(name, *, version):
            ticket = self.state()
            self.assertFalse(ticket["retired"])
            path = self.sql(f"""select public.profile_archive_path(ticket,'{name}') actual,
                 public.profile_archive_path(ticket,'{late}') late from private.campus_profile_runs
                 where user_id='{self.owner}'""")[0]
            self.assertIsNone(path["late"])
            self.assertEqual(path["actual"]["version"], version)
            return (self.fixture.consent_bytes(self.owner) if name == "internal-import.json"
                    else photos.contents[name])
        self.archive.read.side_effect = read
        self.send.side_effect = respond
        self.assertEqual(self.process()["status"], "complete")
        prefix = "us.openai." if self.pipeline == US else "openai."
        self.assertEqual([json.loads(c.args[0])["model"] for c in self.send.call_args_list],
                         [prefix + "gpt-6-luna", prefix + MODELS[self.pipeline]])
        self.assertEqual([c.args[0] for c in self.archive.read.call_args_list], ["internal-import.json", selected])
        self.assertEqual(self.state(), dict(state="complete", calls=2, retired=True, done=True))

    def test_stale_lease_and_caps(self):
        job = self.store.take()
        ticket = job["ticket"]
        self.assertEqual(job["data"]["owner"], self.owner)
        self.assertIsNone(self.store.take())
        self.assertFalse(self.store.guard(uuid4(), "send"))
        self.assertTrue(self.store.directory(ticket).music_identity("person","Example Composer"))
        self.assertTrue(self.store.guard(ticket, "refresh"))
        self.assertTrue(self.store.guard(ticket, "send"))
        self.assertFalse(self.store.guard(ticket, "send"))
        self.sql(f"update private.campus_profile_runs set expires=now() where ticket='{ticket}'")
        self.assertFalse(self.store.guard(ticket, "refresh"))
        self.assertFalse(self.store.guard(ticket, "phase", 4))
        self.assertFalse(self.store.complete(ticket, {}))
        self.assertIsNone(self.store.take())  # paid work never automatically repeats

    def test_denied_worker_tables(self):
        for sql in ["select * from private.campus_profile_runs",
                    "select * from private.personality_jobs",
                    "select public.profile_archive_path(gen_random_uuid(),'internal-import.json')"]:
            with self.assertRaisesRegex(RuntimeError, "permission denied"):
                self.sql(sql, limited=True)

    def test_take_is_exclusive_to_the_authorized_model(self):
        wrong = US if self.pipeline == DEFAULT else DEFAULT
        self.assertIsNone(profile_store.Store(self, pipeline=wrong).take())
        self.assertIsNone(self.sql("select private.campus_profile_take('unknown') job", limited=True)[0]["job"])
        self.assertEqual(self.state(), dict(state="queued", calls=0, retired=True, done=False))
        job = self.store.take()
        self.assertEqual(job["data"]["pipeline"], self.pipeline)
        self.assertIsNone(self.store.take())
        self.assertIsNone(profile_store.Store(self, pipeline=wrong).take())
        # A changed admission can't unlock paid calls on an outstanding ticket.
        self.sql(f"update private.campus_profile_runs set pipeline='{wrong}' where user_id='{self.owner}'")
        self.assertFalse(self.store.guard(job["ticket"], "send"))
        self.assertEqual(self.state()["calls"], 0)

    def test_region_specific_grant_cannot_be_taken_by_a_default_worker(self):
        self.sql(f"update private.campus_profile_runs set pipeline='{US}' where user_id='{self.owner}'")
        self.assertIsNone(profile_store.Store(self).take())
        self.assertIsNone(self.sql("select private.campus_profile_take() job", limited=True)[0]["job"])
        regional = profile_store.Store(self, pipeline=US)
        job = regional.take()
        self.assertEqual(job["data"]["pipeline"], US)
        self.assertTrue(regional.guard(job["ticket"], "send"))

    def test_wrong_model_cannot_be_published(self):
        wrong = MODELS[US if self.pipeline == DEFAULT else DEFAULT]
        publish = self.store.complete
        def test_publication(ticket, report):
            claim, = report["claims"]
            question, = report["questions"]
            for obj in (claim, question["provenance"]):
                original = obj["model"]
                self.assertEqual(original, MODELS[self.pipeline])
                obj["model"] = wrong
                self.assertFalse(publish(ticket, report))
                del obj["model"]
                self.assertFalse(publish(ticket, report))
                obj["model"] = original
            self.assertEqual(self.state(), dict(state="running", calls=1, retired=False, done=False))
            return publish(ticket, report)
        self.store.complete = test_publication
        self.assertEqual(self.process()["status"], "complete")
        self.send.assert_called_once()

    def test_summary_change_after_request(self):
        def mutate(body):
            self.sql(f"""update public.distilled_records set name='changed'
                      where user_id='{self.owner}' and source='amazon'""")
            return campus_profile._fixture(body)
        self.send.side_effect = mutate
        with self.assertRaises(worker.Withdrawn):
            self.process()
        self.assertEqual(self.state(), dict(state="held", calls=1, retired=True, done=False))

    def test_consent_revoked_before_call(self):
        ticket = self.store.take()["ticket"]
        self.sql(f"update private.campus_profile_runs set authorized_until=now() where ticket='{ticket}'")
        self.assertFalse(self.store.guard(ticket, "send"))
        self.assertFalse(self.store.guard(ticket, "refresh"))
        self.assertIsNone(self.sql(f"select public.profile_archive_path('{ticket}','internal-import.json') v")[0]["v"])

    def test_failure_after_receipt_rolls_everything_back(self):
        publish = self.store.complete
        def incomplete(ticket, report):
            return publish(ticket, dict(report, evidence=[]))
        self.store.complete = incomplete
        with self.assertRaisesRegex(RuntimeError, "profile-evidence"):
            self.process()
        self.assertEqual(self.state(), dict(state="held", calls=1, retired=True, done=False))
        for table in ["private.personality_questions", "private.personality_claim_reports",
                      "public.distilled_records"]:
            extra = " and data_type='personality_result'" if table.startswith("public.") else ""
            self.assertEqual(self.sql(f"select from {table} where user_id='{self.owner}'{extra}"), [])

    def test_uncertain_provider_timeout(self):
        self.send.side_effect = BedrockError("timeout", ambiguous=True)
        with self.assertRaises(BedrockError):
            self.process()
        self.assertEqual(self.state(), dict(state="held", calls=1, retired=True, done=False))
        self.assertIsNone(self.store.take())
        self.assertEqual(self.send.call_count, 1)
