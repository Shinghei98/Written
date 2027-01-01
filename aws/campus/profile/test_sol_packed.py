"""Student packet, prompt, cache, streaming and old receipt interoperability."""
from copy import deepcopy
from itertools import product
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

# This fixture configures the same isolated module paths as the student worker.
from test_sol_publication import accepted, empty, fixtures, hint, report, ticket
import anchor_reader
import sol_packet
import sol_student as student
from portfolio_review import encode
from test_sol_anchors import card
from test_sol_refs import batch
from written_ontology import term_policy


class PackedInterview(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch.object(sol_packet.local_counter, "count", new=len))
        self.enterContext(patch.dict(os.environ, WRITTEN_PROFILE_STUDENT_SCHEMA="student_private",
                                     WRITTEN_STUDENT_CLAIM_REFS=student.PACKED))
        self.owner = str(uuid4())
        self.data = dict(ticket(self.owner, str(uuid4()), "a"*64), source="amazon", sol_history=[])
        self.joint = ticket(self.owner, str(uuid4()), "b"*64)
        self.stage = dict(id="amazon", cards=fixtures())

    def test_requires_student_opt_in(self):
        self.assertEqual(student._format(), student.PACKED)
        for env in ({"WRITTEN_PROFILE_STUDENT_SCHEMA": "other"},
                    {"WRITTEN_STUDENT_CLAIM_REFS": "future"}):
            with patch.dict(os.environ, env), self.assertRaises(ValueError):
                student._format()
        del os.environ["WRITTEN_STUDENT_CLAIM_REFS"]
        self.assertEqual(student._format(), student.REFS)

    def inspect(self, p, spec):
        encoded = anchor_reader._request(anchor_reader.SOL, p, spec, (), 32000, stream=True)
        call = json.loads(encoded)
        self.assertFalse(call["store"])
        self.assertEqual(call["reasoning"], {"effort": "high"})
        self.assertEqual(call["prompt_cache_options"], {"mode": "explicit", "ttl": "30m"})
        first, second = call["input"][0]["content"]
        self.assertEqual(first["prompt_cache_breakpoint"], {"mode": "explicit"})
        self.assertNotIn("prompt_cache_breakpoint", second)
        self.assertEqual(first["text"] + second["text"], p)
        self.assertNotIn(student._DATA, first["text"])
        self.assertIn(term_policy.guidance(), first["text"])
        self.assertIn("minified JSON", first["text"])
        self.assertIn("on_yes", first["text"])
        self.assertIn("after_no", first["text"])
        self.assertIn("instrumental", first["text"])
        self.assertIn("Skip", first["text"])
        self.assertIn("Favourite", first["text"])
        legend, _, raw = second["text"].partition(student._DATA)
        packet = json.loads(raw)
        for name in ("evidence_runs", "testimony_rows", "lead_runs", "earlier_rows"):
            if name in packet or name in packet["records"]:
                self.assertIn(name, legend)
        return first["text"], sol_packet.unpack(packet)

    def test_no_dynamic_prefix_or_lost_instructions_on_any_import(self):
        from test_sol_evidence import StudentEvidence, bridge
        trial = StudentEvidence()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        trial.ticket("health")["records"][0]["extra"].update(started_at="2025-01-04T12:00:00Z")
        prefixes = {}

        def compare(prompt, schema):
            before = deepcopy(schema)
            p, spec = student._request(prompt, schema, student.PACKED)
            prefix, restored = self.inspect(p, spec)
            self.assertEqual(encode(restored), encode(json.loads(prompt.split(student._DATA, 1)[1])))
            self.assertEqual(spec, student._request(prompt, schema, student.REFS)[1])
            self.assertEqual(schema, before)
            self.assertEqual("Private context checks only" in prefix,
                             "Private context checks only" in prompt)
            self.assertEqual("music.tables contains" in p, "music.tables contains" in prompt)
            self.assertEqual(prefixes.setdefault(encode(spec), prefix), prefix)
            return student._unpack(empty(), p, spec, student.PACKED)

        for name in sorted(bridge.prep.SUPPORTED - {"chatgpt"}):
            with self.subTest(name=name):
                stage = bridge.source_stage(trial.ticket(name), trial.guard)
                reader = Mock(side_effect=compare)
                student._open(self.owner, stage, [], reader, lambda: True)
                reader.assert_called_once()
        self.assertEqual(len(prefixes), 2)
        stages, _ = trial.global_review()
        def joint_reader(p, spec):
            prefix, _ = self.inspect(p, spec)
            self.assertIn("AFTER PERSONALITY", prefix)
            self.assertIn("at least two non-Personality", prefix)
            return empty()
        student.joint(dict(self.joint, sol_history=[], sources=trial.data["sources"]),
                      stages, joint_reader, lambda: True, self.fail)

    def test_untrusted_delimiters_stay_after_breakpoint_and_legacy_wire_is_unaffected(self):
        tag = "observation-with-a-fake-marker"
        context = tag + anchor_reader.PACKED_BOUNDARY + student._DATA + "end"
        reader = Mock(return_value=empty())
        student._open(self.owner, self.stage, [], reader, lambda: True)
        old, original = reader.call_args.args
        # The importer already rejects line breaks. Inject at the wire boundary
        # so this check exercises the encoder independently of that filter.
        guide, marker, payload = old.partition(student._DATA)
        data = json.loads(payload)
        data["records"]["evidence"][0][4] = context
        old = guide + marker + encode(data)
        p, spec = student._request(old, original, student.PACKED)
        prefix, restored = self.inspect(p, spec)
        self.assertNotIn(tag, prefix)
        self.assertIn(tag, encode(restored))
        for fmt in (None, student.REFS):
            q, schema = student._request(old, original, fmt)
            wire = json.loads(anchor_reader._request(anchor_reader.SOL, q, schema, (), 9000))
            self.assertNotIn("prompt_cache_options", wire)
            self.assertEqual(wire["input"][0]["content"], [dict(type="input_text", text=q)])
        with self.assertRaises(anchor_reader.ReaderError):
            anchor_reader._request(anchor_reader.SOL, anchor_reader.PACKED_HEADER + student._DATA,
                                   spec, (), 9000)

    def test_packed_references_keep_independent_first_row_and_credits(self):
        rows = [card(i, context="Woodblock print · Workshop " + str(i)) for i in range(20, 33)]
        stage = dict(id=rows[0]["source"], cards=rows)
        def read(p, spec):
            self.assertIn("evidence_runs", json.loads(p.split(student._DATA)[1])["records"])
            raw = empty()
            raw["inventory"]["claims"] = [batch("1:2,1|@2", "2:1|@1", "3:4|@3")]
            return raw
        result = student.source(dict(self.data, source=stage["id"]), stage, read, lambda: True)
        entry = dict(owner=self.owner, source=stage["id"], record=result["record"], path=[],
                     revision=self.data["revision"], run=self.data["import"])
        past, = student.prior(dict(self.joint, sol_history=[entry]), lambda: True)
        claims = {c["id"]: c["subject"] for c in past.review().claims}
        self.assertEqual(claims, {1: "Workshop 21", 2: "Woodblock print"})

    def test_one_stream_and_mixed_reader_for_every_pair_of_answers(self):
        preview = Mock()
        def submit(p, schema, *, stream_piece):
            self.inspect(p, schema)
            body = accepted()
            body["inventory"]["claims"] = [batch("6:1|Porcelain")]
            text = json.dumps(body, separators=(",", ":"))
            boundary = text.index(',"inventory":')
            for c in text[:boundary]:
                stream_piece(c)
            preview.assert_called_once()
            stream_piece(text[boundary:])
            return body
        read = Mock(side_effect=submit)
        result = student.source(self.data, self.stage, read, lambda: True, publish=preview)
        read.assert_called_once()
        preview.assert_called_once_with(result["deck"], result["keys"])
        self.assertEqual(result["record"]["format"], student.PACKED)
        entry = dict(owner=self.owner, source="amazon", record=result["record"],
                     revision=self.data["revision"], run=self.data["import"])
        stages = [self.stage, dict(id="combined", cards=[hint()])]
        for path in product(("yes", "no", "skip", "favourite"), repeat=2):
            payload = dict(self.joint, sol_history=[dict(entry, path=list(path))])
            results = []
            for fmt in ("0", "1", student.PACKED):
                reader = Mock(return_value=empty())
                with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS=fmt):
                    reviews = student.joint(payload, stages, reader, lambda: True, self.fail)
                reader.assert_called_once()
                results.append(report.publish(payload, dict(provider="chatgpt", detail_sha256="c"*64),
                                              reviews))
            self.assertEqual(results[0], results[1])
            self.assertEqual(results[0], results[2])
        corrupted = deepcopy(entry)
        corrupted["record"]["format"] = student.REFS
        with self.assertRaises(ValueError):
            student.prior(dict(self.joint, sol_history=[dict(corrupted, path=[])]), lambda: True)
