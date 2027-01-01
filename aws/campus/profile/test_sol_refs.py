"""Synthetic, network-free checks of student evidence references and mixed replay."""
from copy import deepcopy
from itertools import permutations, product
import json
import os
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from jsonschema import Draft202012Validator

from test_sol_publication import accepted, empty, fixtures, hint, report, ticket
from test_breadth_plan import recorded
from test_sol_anchors import card
import sol_student as student


def batch(*items, relation="interest", form="concept", basis="focus"):
    return dict(r=relation, f=form, b=basis, items=list(items))


def inventory(*batches):
    raw = empty()
    raw["inventory"]["claims"] = list(batches)
    return raw


def link(n, *against):
    return dict(i=n, testimony=[], against=list(against))


class ReferenceInventory(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch.dict(os.environ, WRITTEN_PROFILE_STUDENT_SCHEMA="student_private",
                                     WRITTEN_STUDENT_CLAIM_REFS="1"))
        self.owner = str(uuid4())
        self.rows = [card(72, context="Arctic terns · migration ecology"),
                     card(18, context="Green glass · lapidary"),
                     card(51, context="Garden paths · 栽培")]
        self.stage = dict(id="amazon", cards=fixtures())
        self.data = dict(ticket(self.owner, str(uuid4()), "a"*64), source="amazon", sol_history=[])
        self.joint = ticket(self.owner, str(uuid4()), "b"*64)

    def review(self, raw, rows=None, errors=None):
        cards = self.rows if rows is None else rows
        stage = dict(id=cards[0]["source"], cards=cards)
        before = deepcopy(raw)

        def read(prompt, schema):
            p, spec = student._request(prompt, schema, student.REFS)
            return student._unpack(raw, p, spec, student.REFS, errors)

        reader = Mock(side_effect=read)
        cur = student._open(self.owner, stage, [], reader, lambda: True)
        reader.assert_called_once()
        self.assertEqual(raw, before)
        return {c["id"]: c for c in cur.review().claims}

    def test_only_inventory_shape_and_wire_instructions_change(self):
        for name, cards in (("amazon", self.rows), ("health", [card(source="health")])):
            reader = Mock(return_value=empty())
            student._open(self.owner, dict(id=name, cards=cards), [], reader, lambda: True)
            prompt, schema = reader.call_args.args
            original = deepcopy(schema)
            self.assertEqual(student._request(prompt, schema, None), (prompt, original))
            p, spec = student._request(prompt, schema, student.REFS)
            Draft202012Validator.check_schema(spec)
            self.assertEqual(schema, original)
            self.assertEqual(p.partition(student._DATA)[2], prompt.partition(student._DATA)[2])
            self.assertEqual(p.partition("Inventory wire")[0],
                             prompt.partition("One compact object per proposition")[0])
            self.assertEqual(p.partition("Independent coverage check")[2],
                             prompt.partition("Independent coverage check")[2])
            props = spec["properties"]
            fields = props["plan"]["properties"]["claims"]["items"]["properties"]
            items = props["inventory"]["properties"]["claims"]["items"]["properties"]
            for k in ("r", "f", "b"):
                self.assertEqual(fields[k], items[k])
            self.assertEqual(set(items), {"r", "f", "b", "items"})
            for wire in (spec, original):
                del wire["properties"]["inventory"]["properties"]["claims"]["items"]
            self.assertEqual(spec, original)

    def test_scoped_source_cannot_lift_a_context_into_an_interest(self):
        for src in ("location", "google_calendar", "health"):
            rows = [card(source=src, context="Marsh trail · north entrance")]
            raw = inventory(batch("7:1|@1", relation="context", basis="exposure"))
            self.assertEqual(self.review(raw, rows)[7]["relation"], "context")
            with self.assertRaises(ValueError):
                self.review(inventory(batch("7:1|@1")), rows)

    def test_default_is_scoped_to_students_and_rollback_is_explicit(self):
        del os.environ["WRITTEN_STUDENT_CLAIM_REFS"]
        self.assertEqual(student._format(), student.REFS)
        with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS="0"):
            self.assertIsNone(student._format())
        del os.environ["WRITTEN_PROFILE_STUDENT_SCHEMA"]
        self.assertIsNone(student._format())

    def test_reference_wire_on_every_supported_import_shape(self):
        del os.environ["WRITTEN_STUDENT_CLAIM_REFS"]
        from test_sol_evidence import StudentEvidence, bridge

        trial = StudentEvidence()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        # The fixture has a duration. Its dated workout permits a Health check.
        trial.ticket("health")["records"][0]["extra"].update(started_at="2025-01-04T12:00:00Z")
        def check_request(prompt, schema):
            self.assertIn("Inventory wire refs-v1", prompt)
            fields = schema["properties"]["inventory"]["properties"]["claims"]["items"]
            self.assertEqual(set(fields["properties"]), {"r", "f", "b", "items"})
            return empty()

        for source in sorted(bridge.prep.SUPPORTED - {"chatgpt"}):
            with self.subTest(source=source):
                stage = bridge.source_stage(trial.ticket(source), trial.guard)
                reader = Mock(side_effect=check_request)
                data = dict(self.data, source=source)
                result = student.source(data, stage, reader, lambda: True)
                reader.assert_called_once()
                self.assertEqual(result["record"]["format"], student.REFS)
                self.assertEqual(result["deck"]["root"], 0)
        stages, _ = trial.global_review()
        reader = Mock(side_effect=check_request)
        student.joint(dict(self.joint, sol_history=[], sources=trial.data["sources"]),
                      stages, reader, lambda: True, self.fail)
        reader.assert_called_once()

    def test_row_ids_are_local_and_only_first_citation_controls_parts(self):
        for rows in permutations(self.rows):
            rows = list(rows)
            for n, row in enumerate(rows, 1):
                other = 1 + n % len(rows)
                raw = inventory(batch(f"9:{n},{other}|@2|@1"))
                c = self.review(raw, rows)[9]
                self.assertEqual(c["support"], [n, other])
                self.assertEqual(c["subject"], row["context"].split(" · ")[1])
                self.assertTrue(c["logic"].endswith(" · " + row["context"].split(" · ")[0]))
                raw["inventory"]["links"] = [link(9, other)]
                self.assertEqual(self.review(raw, rows), {})

    def test_no_private_recursive_or_out_of_bounds_substitution(self):
        rows = [card(1, context="Garden paths"), card(2, context="Action only")]
        raw = inventory(batch("1:1|@1", "2:2|@1", "3:1|@2", "4:1|@0", "5:1|@01",
                              "6:1|@id", "7:1|@context.id", "8:1|@1|@3", "9:7|@1"))
        claims = self.review(raw, rows)
        self.assertEqual(set(claims), {1})
        self.assertEqual(claims[1]["subject"], "Garden paths")
        for value in ("@context", "@2", "@title", "a|b", "private@example.invalid"):
            with self.assertRaises(ValueError):
                student._part("@1", value + " · outside")

    def test_same_row_credit_and_structured_field_only(self):
        rows = [recorded(1, "First frost", artist="Shelter"),
                recorded(2, "北 | 南", composer="澄")]
        raw = inventory(batch("1:1|@artist/title", "2:2|@composer/title", "3:2,1|@artist/title",
                              "4:1,2|@composer/title", "5:1|@1", form="work"))
        claims = self.review(raw, rows)
        self.assertEqual({n: c["subject"] for n, c in claims.items()},
                         {1: "Shelter’s First frost", 2: "澄’s 北 | 南"})

    def test_invalid_entries_cannot_move_links_or_change_other_claims(self):
        raw = inventory(batch("7:1|@1", "8:2|@1", "9:1|@2", "11:2|@2", "12:3|@1"),
                        batch("7:3|@2", "not-an-id", "14:1,|@1", "15:1|@1|x|y",
                              "16:0|@1", "17:1,1|@1", "18:1,88|@1", "19:1|lapidary",
                              form="object"))
        raw["inventory"]["links"] = [link(7, 1), link(8, 1), link(8, 3),
                                      link(9, 99), link(11, 1), link(14, 1)]
        errors = []
        claims = self.review(raw, errors=errors)
        self.assertEqual(set(claims), {11, 12})
        self.assertEqual(claims[11]["against"], [1])
        self.assertEqual(claims[12]["against"], [])
        self.assertIn("duplicate claim ID", errors)
        self.assertIn("unexpected inventory separator", errors)

    def test_no_inventory_redefinition_of_the_streamed_plan(self):
        raw = accepted()
        raw["inventory"]["claims"] = [batch("1:3|@1")]
        with self.assertRaises(ValueError):
            self.review(raw, fixtures())
        raw["inventory"]["claims"] = [batch("6:1|Porcelain")]
        raw["inventory"]["links"] = [link(1, 3)]
        with self.assertRaises(ValueError):
            self.review(raw, fixtures())

    def streamed(self, compressed):
        raw = accepted()
        if compressed:
            raw["inventory"]["claims"] = [batch("6:1|Porcelain")]
        preview = Mock()

        def submit(prompt, schema, *, stream_piece):
            text = json.dumps(raw)
            boundary = text.index(', "inventory":')
            for offset in range(0, boundary, 7):
                stream_piece(text[offset:min(offset+7, boundary)])
            preview.assert_called_once()
            stream_piece(text[boundary:])
            return raw

        read = Mock(side_effect=submit)
        with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS=str(int(compressed))):
            response = student.source(self.data, self.stage, read, lambda: True, publish=preview)
        read.assert_called_once()
        preview.assert_called_once_with(response["deck"], response["keys"])
        self.assertEqual(response["record"]["body"], raw)
        return response

    def entry(self, result, path):
        return dict(owner=self.owner, source="amazon", revision=self.data["revision"],
                    run=self.data["import"], record=result["record"], path=path)

    def test_four_choices_and_mixed_replay_preserve_legacy_publication(self):
        old, new = self.streamed(False), self.streamed(True)
        self.assertEqual(old["deck"], new["deck"])
        self.assertEqual(old["keys"], new["keys"])
        self.assertNotIn("format", old["record"])
        self.assertEqual(new["record"]["format"], student.REFS)
        stages = [self.stage, dict(id="combined", cards=[hint()])]
        meta = dict(provider="chatgpt", detail_sha256="c"*64)
        for path in product(("yes", "no", "skip", "favourite"), repeat=2):
            published = []
            for flag, source in (("0", old), ("1", old), ("0", new), ("1", new)):
                data = dict(self.joint, sol_history=[self.entry(source, list(path))])
                reader = Mock(return_value=empty())
                with patch.dict(os.environ, WRITTEN_STUDENT_CLAIM_REFS=flag):
                    reviews = student.joint(data, stages, reader, lambda: True, self.fail)
                reader.assert_called_once()
                published.append(report.publish(data, meta, reviews))
            self.assertTrue(all(x == published[0] for x in published), path)

    def test_mixed_prefix_joint_uses_row_ids_and_independent_sources(self):
        prefix = [self.entry(self.streamed(False), ["yes", "no"])]
        video = dict(id="youtube", cards=[card(722, "youtube", "Liked video",
                                               "Marine birds · Arctic terns")])
        data = dict(ticket(self.owner, str(uuid4()), "d"*64), source="youtube", sol_history=prefix)
        result = student.source(data, video, lambda *_: inventory(batch("9:1|@2")), lambda: True)
        history = prefix + [dict(owner=self.owner, source="youtube", revision=data["revision"],
                                 run=data["import"], record=result["record"], path=[])]
        joint = dict(self.joint, sol_history=history, sources=["amazon", "youtube", "chatgpt"])
        stages = [self.stage, video, dict(id="combined", cards=[hint()])]

        def read(prompt, schema):
            packet = json.loads(prompt.partition(student._DATA)[2])
            self.assertEqual([t["answer"] for t in packet["testimony"]], ["yes", "no"])
            evidence = packet["records"]["evidence"]
            v, = [row[0] for row in evidence if row[1] == "youtube"]
            book, = [row[0] for row in evidence if row[4] == "Marine birds guide"]
            return inventory(batch(f"7:{v},{book}|@1", f"9:{v}|@2"))

        reader = Mock(side_effect=read)
        reviews = student.joint(joint, stages, reader, lambda: True, self.fail)
        reader.assert_called_once()
        source_claim, = reviews[1].review().claims
        self.assertEqual(source_claim["subject"], "Arctic terns")
        combined, = reviews[-1].review().claims
        self.assertEqual((combined["id"], combined["subject"]), (7, "Marine birds"))

    def test_tampered_format_evidence_or_claim_cannot_replay(self):
        source = self.streamed(True)
        for change in ("wire", "evidence", "body", "unsupported"):
            entry = self.entry(deepcopy(source), ["yes", "yes"])
            record = entry["record"]
            if change == "wire":
                del record["format"]
            elif change == "evidence":
                record["stage"]["cards"][0]["context"] = "Other materials"
            elif change == "body":
                record["body"]["inventory"]["claims"][0]["items"][0] = "6:2|@1"
            else:
                record["format"] = "unknown"
            with self.subTest(change=change), self.assertRaises(ValueError):
                student.prior(dict(self.joint, sol_history=[entry]), lambda: True)
