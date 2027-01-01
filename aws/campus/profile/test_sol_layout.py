"""Offline parity checks for the references guide with packed inputs and caching."""
from copy import deepcopy
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from test_sol_publication import accepted, empty, fixtures, hint, ticket
import anchor_reader
from portfolio_review import encode
import sol_packet
import sol_student as student
from test_sol_anchors import card
from test_sol_refs import batch, inventory


def wire(prompt, schema, model=anchor_reader.SOL):
    return json.loads(anchor_reader._request(model, prompt, schema, (), 32000, stream=True))


class LayoutInterview(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch.object(sol_packet.local_counter, "count", new=len))
        self.enterContext(patch.dict(os.environ, WRITTEN_PROFILE_STUDENT_SCHEMA="student_private",
                                     WRITTEN_STUDENT_CLAIM_REFS="layout-v1"))
        self.owner = str(uuid4())
        self.stage = dict(id="amazon", cards=fixtures())
        self.data = dict(ticket(self.owner, str(uuid4()), "a"*64), source="amazon", sol_history=[])
        self.joint = ticket(self.owner, str(uuid4()), "b"*64)

    def test_only_opted_in_students(self):
        self.assertEqual(student._format(), student.LAYOUT)
        with patch.dict(os.environ, WRITTEN_PROFILE_STUDENT_SCHEMA="other"), self.assertRaises(ValueError):
            student._format()
        del os.environ["WRITTEN_STUDENT_CLAIM_REFS"]
        self.assertEqual(student._format(), student.REFS)

    def compare(self, original, schema, *, joint=False):
        before = deepcopy(schema)
        refs, previous = student._request(original, schema, student.REFS)
        layout, spec = student._request(original, schema, student.LAYOUT)
        self.assertEqual(schema, before)
        self.assertEqual(json.dumps(spec), json.dumps(previous))
        guide, _, raw = refs.partition(student._DATA)
        instructions, boundary, tail = layout.partition(anchor_reader.LAYOUT_BOUNDARY)
        self.assertEqual(instructions, guide)
        legend, _, encoded = tail.partition(student._DATA)
        packet = json.loads(encoded)
        self.assertEqual(encoded, encode(sol_packet.pack(json.loads(raw), joint=joint)))
        self.assertEqual(encode(sol_packet.unpack(packet)), encode(json.loads(raw)))
        for key in ("evidence_runs", "lead_runs", "testimony_rows", "earlier_rows"):
            self.assertEqual(key in legend, key in packet or key in packet["records"])
        if packet == json.loads(raw) and (joint or not packet["source_leads"]):
            self.assertEqual(legend, "")

        # No change to inference settings or output structure on the actual wire.
        old, new = wire(refs, previous), wire(layout, spec)
        self.assertEqual(new.pop("prompt_cache_options"), dict(mode="explicit", ttl="30m"))
        self.assertEqual(new["input"][0]["content"], [
            dict(type="input_text", text=guide, prompt_cache_breakpoint=dict(mode="explicit")),
            dict(type="input_text", text=boundary + tail)])
        new["input"][0]["content"] = [dict(type="input_text", text=refs)]
        self.assertEqual(old, new)
        return student._unpack(empty(), layout, spec, student.LAYOUT)

    def test_exact_refs_guide_and_packet_for_every_import_and_personality(self):
        from test_sol_evidence import StudentEvidence, bridge
        trial = StudentEvidence()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        trial.ticket("health")["records"][0]["extra"].update(started_at="2025-01-04T12:00:00Z")
        for source in sorted(bridge.prep.SUPPORTED - {"chatgpt"}):
            with self.subTest(source=source):
                stage = bridge.source_stage(trial.ticket(source), trial.guard)
                reader = Mock(side_effect=self.compare)
                student._open(self.owner, stage, [], reader, trial.guard)
                reader.assert_called_once()
        stages, _ = trial.global_review()
        data = dict(self.joint, sol_history=[], sources=trial.data["sources"])
        previous = student._joint_sources(data, stages[:-1], trial.guard)
        reader = Mock(side_effect=lambda p, s: self.compare(p, s, joint=True))
        student._open(self.owner, stages[-1], previous, reader, trial.guard)
        reader.assert_called_once()

    def test_untrusted_markers_do_not_enable_or_extend_caching(self):
        reader = Mock(return_value=empty())
        student._open(self.owner, self.stage, [], reader, lambda: True)
        prompt, schema = reader.call_args.args
        guide, sep, raw = prompt.partition(student._DATA)
        packet = json.loads(raw)
        packet["records"]["evidence"][0][4] = "private observation " + anchor_reader.LAYOUT_BOUNDARY
        prompt = guide + sep + encode(packet)
        self.compare(prompt, schema)
        layout, spec = student._request(prompt, schema, student.LAYOUT)
        self.assertNotIn("private observation", wire(layout, spec)["input"][0]["content"][0]["text"])
        self.assertNotIn("prompt_cache_options", wire(layout, spec, anchor_reader.LUNA))
        # Include a literal newline as well as the escaped JSON version.
        self.assertNotIn("prompt_cache_options", wire(prompt + anchor_reader.LAYOUT_BOUNDARY, schema))
        with self.assertRaises(ValueError):
            student._request(anchor_reader.LAYOUT_BOUNDARY + prompt, schema, student.LAYOUT)

    def test_packed_rows_resolve_references_and_drop_only_bad_items_as_before(self):
        rows = [card(i, context=f"Woodblock print · Workshop {i}") for i in range(12)]
        stage = dict(id="amazon", cards=rows)
        reader = Mock(return_value=empty())
        student._open(self.owner, stage, [], reader, lambda: True)
        raw = inventory(batch("1:2,1|@2", "2:1|@1", "3:4|@3", "4:999|@1"))
        variants = []
        for fmt in (student.REFS, student.LAYOUT):
            prompt, schema = student._request(*reader.call_args.args, fmt)
            if fmt == student.LAYOUT:
                self.assertIn("evidence_runs", json.loads(prompt.partition(student._DATA)[2])["records"])
            errors = []
            variants.append((student._unpack(raw, prompt, schema, fmt, errors), errors))
        self.assertEqual(*variants)
        unpacked, errors = variants[-1]
        self.assertEqual([c["v"] for c in unpacked["inventory"]["claims"]],
                         ["concept focus|Workshop 1", "concept focus|Woodblock print"])
        self.assertEqual(len(errors), 2)

    def test_streaming_publishes_same_deck_before_inventory_once(self):
        raw = accepted()
        raw["inventory"]["claims"] = [batch("6:1|Porcelain")]
        preview = Mock()

        def stream(prompt, schema, *, stream_piece):
            self.assertIn("prompt_cache_options", wire(prompt, schema))
            text = json.dumps(raw, indent=2)
            split = text.index('"inventory"')
            for char in text[:split]:
                stream_piece(char)
            preview.assert_called_once()
            stream_piece(text[split:])
            return raw

        reader = Mock(side_effect=stream)
        result = student.source(self.data, self.stage, reader, lambda: True, publish=preview)
        reader.assert_called_once()
        self.assertEqual(result["record"]["format"], student.LAYOUT)
        preview.assert_called_once_with(result["deck"], result["keys"])
        with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS="1"):
            old = student.source(self.data, self.stage, Mock(return_value=raw), lambda: True)
        for key in ("deck", "questions", "keys"):
            self.assertEqual(result[key], old[key])

    def test_mixed_history_replay_binds_format_and_keeps_answers_after_personality(self):
        stages = [self.stage, dict(id="youtube", cards=[card(81, "youtube", "Liked video")]),
                  dict(id="twitter", cards=[card(82, "twitter", "following")]),
                  dict(id="photos", cards=[card(83, "photos", "Album")])]
        history = []
        for stage, flag in zip(stages, ("0", "1", student.PACKED, student.LAYOUT), strict=True):
            data = dict(self.data, source=stage["id"], sol_history=history)
            read = Mock(return_value=accepted() if not history else empty())
            if flag == student.LAYOUT:
                student._open(self.owner, stage, student.prior(data, lambda: True), self.compare, lambda: True)
            with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS=flag):
                result = student.source(data, stage, read, lambda: True)
            read.assert_called_once()
            history.append(dict(owner=self.owner, source=stage["id"], revision=data["revision"],
                                run=data["import"], record=result["record"],
                                path=["yes", "no"] if not history else []))
        data = dict(self.joint, sol_history=history, sources=[s["id"] for s in stages] + ["chatgpt"])
        combined = dict(id="combined", cards=[hint()])
        previous = student._joint_sources(data, stages, lambda: True)
        student._open(self.owner, combined, previous, lambda p, s: self.compare(p, s, joint=True), lambda: True)
        reader = Mock(return_value=empty())
        reviews = student.joint(data, stages + [combined], reader, lambda: True, self.fail)
        reader.assert_called_once()
        self.assertEqual(len(reviews), len(stages)+1)
        prompt, schema = reader.call_args.args
        content = wire(prompt, schema)["input"][0]["content"]
        packet = json.loads(content[1]["text"].partition(student._DATA)[2])
        self.assertIn("testimony_rows", packet)
        self.assertEqual([a["answer"] for a in sol_packet.unpack(packet)["testimony"]], ["yes", "no"])
        for i in range(len(history)):
            changed = deepcopy(data)
            record = changed["sol_history"][i]["record"]
            record["format"] = student.PACKED if record.get("format") == student.LAYOUT else student.LAYOUT
            with self.subTest(i=i), self.assertRaises(ValueError):
                student.prior(changed, lambda: True)
