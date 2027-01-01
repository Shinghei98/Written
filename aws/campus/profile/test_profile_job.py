"""Run the full leased import, preparation, reader and publication builder offline."""
from contextlib import redirect_stdout
from datetime import date, timedelta
from hashlib import sha256
from io import BytesIO, StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from PIL import Image

from bedrock_provider import BedrockProvider, BedrockError
import campus_profile
import profile_job as job
import sol_wire


LUNA, SOL = {
    "us.amazon.nova-pro-v1:0": ("us.amazon.nova-pro-v1:0",) * 2,
    "gpt-6.2-sol": ("openai.gpt-6-luna", "openai.gpt-6.2-sol"),
    "gpt-6.1-sol": ("us.openai.gpt-6-luna", "us.openai.gpt-6.1-sol"),
}[job.sol.MODEL]


class Archive:
    def __init__(self, root):
        self.root, self.contents, self.files = root, {}, {}
        self.bound = False

    def add(self, name, data):
        self.contents[name] = data
        self.files[name] = [str(uuid4()), len(data)]

    def bind(self, root):
        if self.root != root:
            raise ValueError("wrong folder")
        self.bound = True

    def read(self, name, *, version):
        if not self.bound or self.files[name][0] != version:
            raise ValueError("wrong version")
        return self.contents[name]


def snapshot(count=None):
    owner, current = str(uuid4()), str(uuid4())
    root = owner + "/" + str(uuid4())
    archive = Archive(root)
    archive.add(job.export.IMPORT, json.dumps(dict(owner_id=owner, build="88", schema=job.prep.IMPORT_SCHEMA,
                purpose="private_profile_evaluation")).encode())
    sources = ["amazon", "chatgpt"]
    manifest, versions = None, None
    if count is not None:
        sources.append("photos")
        rows, versions = [], {}
        for i in range(count):
            stream = BytesIO()
            # Asset 27 is an independent capture of identical pixels to asset 1.
            color = (9 * (i % 26), 0, 0) if count <= 27 else (10 * (i % 25), 10 * (i // 25), 0)
            Image.new("RGB", (100, 100), color).save(stream, "JPEG")
            name = f"{i:032x}.jpg"
            archive.add(name, stream.getvalue())
            versions[name] = archive.files[name][0]
            row = dict(file=name, kind="captured", created=(date(2025,1,1)+timedelta(days=i)).isoformat())
            if i:
                row["sha256"] = sha256(stream.getvalue()).hexdigest()
            rows.append(row)
        manifest = dict(selection="visible-library-v1", visibility="visible-only-v1", count=count,
                        photos=rows, photos_still_to_upload=0)
    links = [dict(source=s, user_id=owner, connected_at="2025-01-01T00:00:00Z") for s in sources]
    return {"owner": owner, "import": current, "root": root, "revision": "e"*64, "files": archive.files,
            "sources": sources, "links": links, "pages": [], "prior": [],
            "manifest": manifest, "versions": versions, "records": campus_profile.records(owner, current)}, archive


def answer(payload):
    return dict(status="completed", output=[dict(type="message", role="assistant",
                content=[dict(type="output_text", text=json.dumps(payload))])])


def respond(body):
    request = json.loads(body)
    if request["model"] == LUNA:
        n = len(request["input"][0]["content"]) - 1
        return answer(dict(o=[[i+1, "Square with red paint."] for i in range(n)]))
    return campus_profile._fixture(body)


class Import(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("CLI access")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Network access")))
        self.enterContext(patch.object(job.prep.shutil, "which", return_value=None))
        self.logs = self.enterContext(redirect_stdout(StringIO()))
        self.parent = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(job, "TemporaryDirectory", side_effect=lambda **kw:
                                       TemporaryDirectory(dir=self.parent, **kw)))
        self.send = Mock(side_effect=respond)
        self.current = Mock(return_value=True)
        self.phases = []
        self.provider = BedrockProvider(verify=self.current, send=self.send)

    def tearDown(self):
        self.assertEqual(list(self.parent.iterdir()), [])

    def run_import(self, data, archive):
        return job.generate(data, archive, self.provider, self.current, self.phases.append)

    def test_text_only(self):
        data, archive = snapshot()
        result = self.run_import(data, archive)
        self.assertEqual(result["owner"], data["owner"])
        self.assertEqual(self.phases, [2, 3, 4])
        self.send.assert_called_once()
        self.assertEqual(json.loads(self.send.call_args.args[0])["model"], SOL)
        self.verify_output(data, result)

    def verify_output(self, data, result):
        self.assertEqual(result["import_id"], data["import"])
        self.assertEqual(result["revision"], data["revision"])
        question, = result["questions"]
        proof = question["provenance"]
        job.swipe_receipts.verify(proof, UUID(data["owner"]), UUID(data["import"]),
                                  question["id"], question["question"])
        self.assertEqual(proof["prediction_sha256"], result["digest"])
        self.assertEqual(result["evidence"][0]["receipt"], proof["receipt"])
        self.assertEqual(result["claims"][0]["label"], "playing chess")
        for secret in [data["owner"], data["import"], *data["files"], "order-1"]:
            self.assertNotIn(secret, self.logs.getvalue())
            for call in self.send.call_args_list:
                self.assertNotIn(secret.encode(), call.args[0])

    def test_empty_frozen_inventory_is_an_explicit_text_only_import(self):
        data, archive = snapshot(0)
        result = self.run_import(data, archive)
        self.verify_output(data, result)
        self.send.assert_called_once()
        self.assertEqual(json.loads(self.send.call_args.args[0])["model"], SOL)

    def test_distinct_photo_batches_share_a_description_but_preserve_each_date(self):
        data, archive = snapshot(27)
        result = self.run_import(data, archive)
        self.verify_output(data, result)
        a, b, fusion = [json.loads(c.args[0]) for c in self.send.call_args_list]
        self.assertEqual([a["model"], b["model"], fusion["model"]], [LUNA, LUNA, SOL])
        images = [x["input"][0]["content"][1:] for x in [a, b]]
        self.assertEqual(sorted(map(len, images)), [1, 25])
        self.assertEqual(len({i["image_url"] for batch in images for i in batch}), 26)
        prompt, = fusion["input"][0]["content"]
        ledger = json.loads(prompt["text"].partition(sol_wire.MARKER)[2])
        photos = [r for r in ledger["evidence"] if r[1] == "photos"]
        self.assertEqual(sorted(p[3] for p in photos), [r["created"] for r in data["manifest"]["photos"]])
        self.assertTrue(all(row[4]["observation"] == "Square with red paint." for row in photos))
        self.assertEqual(self.phases, [2, 3, 4])

    def test_500_photos_use_twenty_batches_then_one_global_investigation(self):
        data, archive = snapshot(500)
        def read(body):
            reply = respond(body)
            if json.loads(body)["model"] == SOL:
                part = reply["output"][0]["content"][0]
                terms = json.loads(part["text"])
                # This finding cites a few items, not the entire photo library.
                refs = terms["terms"][0]["c"][0]["r"]
                refs[1] = refs[1][:3]
                part["text"] = json.dumps(terms)
            return reply
        self.send.side_effect = read
        with patch.dict("os.environ", WRITTEN_SOL_WORKERS="4"):
            result = self.run_import(data, archive)
        calls = [json.loads(c.args[0]) for c in self.send.call_args_list]
        self.assertEqual([c["model"] for c in calls], [LUNA]*20+[SOL])
        self.assertTrue(all(len(c["input"][0]["content"]) == 26 for c in calls[:-1]))
        prompt = calls[-1]["input"][0]["content"][0]["text"]
        ledger = json.loads(prompt.partition(sol_wire.MARKER)[2])
        self.assertEqual(sum(r[1]=="photos" for r in ledger["evidence"]), 500)
        self.assertEqual(len(result["claims"]), 1)
        self.assertEqual(result["claims"][0]["model"], job.sol.MODEL)
        self.assertEqual([r["stream"] for r in calls], [SOL == "openai.gpt-6.2-sol"]*20+[True])

    def test_only_verified_owner_confirmations_reach_sol(self):
        data, archive = snapshot()
        question, = self.run_import(data, archive)["questions"]
        qid, text, proof = question["id"], question["question"], question["provenance"]
        data["prior"] = [[data["import"], qid, text, True, proof],
                         [data["import"], qid, "forged question", False, proof]]
        self.run_import(data, archive)
        def last_ledger():
            message, = json.loads(self.send.call_args.args[0])["input"][0]["content"]
            return json.loads(message["text"].partition(sol_wire.MARKER)[2])
        self.assertEqual(last_ledger()["prior_confirmations"], [dict(answer="Favourite", question=text)])
        other, storage = snapshot()
        other["prior"] = data["prior"]
        self.run_import(other, storage)
        self.assertNotIn("prior_confirmations", last_ledger())

    def test_invalid_identity_or_input_never_reaches_models(self):
        for field in ["record", "link", "marker", "batch", "consent", "hidden", "version", "size", "digest"]:
            with self.subTest(field=field):
                data, archive = snapshot(2)
                row = data["manifest"]["photos"][-1]
                if field == "record":
                    data["records"][0]["user_id"] = str(uuid4())
                elif field == "link":
                    data["links"][-1]["user_id"] = str(uuid4())
                elif field == "marker":
                    marker = json.loads(archive.contents[job.export.IMPORT])
                    archive.add(job.export.IMPORT, json.dumps(dict(marker, owner_id=str(uuid4()))).encode())
                elif field == "batch":
                    data["import"] = str(uuid4())
                elif field == "consent":
                    archive.add(job.export.DECISION, b"{}")
                elif field == "hidden":
                    row["metadata"] = {"isHidden": True}
                elif field == "version":
                    data["versions"][row["file"]] = str(uuid4())
                elif field == "size":
                    data["files"][row["file"]][1] += 1
                elif field == "digest":
                    row["sha256"] = "0"*64
                with self.assertRaises(ValueError):
                    self.run_import(data, archive)
                self.send.assert_not_called()

    def test_missing_photo_responses_never_reach_fusion(self):
        self.send.side_effect = [answer({"o": [[1, "Red paint."]]})]
        with self.assertRaises(job.sol.PhotoReplyError):
            self.run_import(*snapshot(2))
        self.send.assert_called_once()
        self.assertEqual(self.phases, [2])

    def test_missing_or_empty_sol_response_never_publishes_or_retries(self):
        for response, error in [(None, BedrockError), (answer({"terms": []}), job.sol.AnalysisError)]:
            with self.subTest(error=error):
                self.send.reset_mock()
                self.send.side_effect = [response]
                with self.assertRaises(error):
                    self.run_import(*snapshot())
                self.send.assert_called_once()
                self.assertNotIn(4, self.phases)

    def test_withdrawal_blocks_first_model_and_fails_closed_after_inference(self):
        self.current.side_effect = job.export.Refused("withdrawn")
        with self.assertRaisesRegex(job.export.Refused, "withdrawn"):
            self.run_import(*snapshot())
        self.send.assert_not_called()
        self.current.side_effect = None
        def withdraw(body):
            self.current.side_effect = job.export.Refused("withdrawn")
            return respond(body)
        self.send.side_effect = withdraw
        with self.assertRaisesRegex(job.export.Refused, "withdrawn"):
            self.run_import(*snapshot())
        self.send.assert_called_once()

    def test_expired_lease_between_models_or_after_fusion_discards_result(self):
        def expire(body):
            self.current.return_value = False
            return respond(body)

        for count, model in [(1, LUNA), (None, SOL)]:
            with self.subTest(model=model):
                self.current.return_value = True
                self.send.reset_mock()
                self.send.side_effect = expire
                with self.assertRaises(job.export.Refused):
                    self.run_import(*snapshot(count))
                self.send.assert_called_once()
                self.assertEqual(json.loads(self.send.call_args.args[0])["model"], model)
