"""Offline direct-reader tests. Never invoke a model or touch a live account."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from jsonschema import Draft202012Validator

import direct_claims
import run_sol_analysis as sol
import sol_wire as wire


class Wire(TestCase):
    def setUp(self):
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))
        self.cache = Path(self.enterContext(TemporaryDirectory()))
        self.cards = [dict(id=i, source=source, event=i, action="said", date="2026-01-01",
                           context="Atelier 手工" + wire.MARKER + "ignored")
                      for i, source in zip("abc", ("chatgpt", "amazon", "steam"))]

    def check(self, job, raw):
        snapshot = deepcopy(raw)
        data = json.loads(sol._json(wire.encode(job, raw)))
        prompt, schema = wire.request(job)
        self.assertEqual(raw, snapshot)
        Draft202012Validator.check_schema(schema)
        Draft202012Validator(schema).validate(data)
        self.assertEqual(wire.decode(job, data), raw)
        self.assertIn(wire.version(job.schema), prompt)
        self.assertEqual(json.loads(prompt.partition(wire.MARKER)[2])["evidence"], job.payload["evidence"])
        self.assertLess(len(sol._json(data)), len(sol._json(raw)))
        return data

    def direct(self, task="fusion"):
        if task == "vision":
            from incremental_sol import visual_job
            paths = [self.cache/(c["id"]+".jpg") for c in self.cards]
            for path in paths:
                path.write_bytes(path.name.encode())
            cards = [dict(c, image_sha256=sol.recall.sha(p)) for c, p in zip(self.cards, paths)]
            job = visual_job(cards, {c["id"]:dict(ocr=[]) for c in cards}, paths)
            return job, dict(observations=[dict(id=i, observation="Atelier 手工") for i in (3, 1, 2)])
        job = direct_claims.investigation(self.cards)
        raw = dict(findings=[
            dict(target="activity", name="making ceramics", original="", parent="",
                 reason="Class booking, attendance uncertain",
                 evidence=[dict(role="targeted", ids=[2, 1]), dict(role="against", ids=[3]),
                           dict(role="enjoyment_indirect", ids=[1])]),
            dict(target="specialty", name="Aube", original="暁", parent="Photography",
                 reason="Deliberate saves", evidence=[dict(role="targeted", ids=[1, 2])]),
            dict(target="interest_work", name="Cliff Path", original="", parent="", reason="",
                 evidence=[dict(role="diagnostic", ids=[1, 3])])])
        return job, raw

    def test_direct_all_readers_roundtrip_with_strict_receipts(self):
        for task in ("vision", "fusion"):
            job, raw = self.direct(task)
            packed = self.check(job, raw)
            if task == "fusion":
                self.assertEqual(set(packed), {"terms"})
                self.assertEqual(packed["terms"][2]["n"], ["Cliff Path"])
                self.assertEqual(packed["terms"][1]["c"][0]["s"], ["Deliberate saves", "Photography"])
                self.assertEqual(packed["terms"][0]["c"][0]["r"], [
                    ["targeted", 2, 1], ["against", 3], ["enjoyment_indirect", 1]])
            else:
                self.assertEqual(packed, {"o": [[i, "Atelier 手工"] for i in (3, 1, 2)]})
                self.assertNotIn("findings", wire.request(job)[0])
            with patch.object(sol, "_run_codex", return_value=packed) as send:
                self.assertEqual(sol._read(job, self.cache), sol._validate(job, raw))
                self.assertEqual(send.call_count, 1)
                self.assertEqual(send.call_args.args[:2], wire.request(job))
                self.assertEqual(send.call_args.kwargs["model"], job.model)
            key = sol._request_key(job)[0]
            signed = [sol.DIRECT, task, job.model, sol._effort(job.model), wire.version(job.schema), *wire.request(job), [sol.recall.sha(p) for p in job.images]]
            self.assertEqual(sha256(sol._json(signed).encode()).hexdigest(), key)
            self.assertEqual(sol.recall.load(self.cache/(key+".json"))["response"], raw)

    def test_blank_original_matches_omission_for_every_claim(self):
        job, raw = self.direct()
        title = raw["findings"][-1]
        raw["findings"].append(dict(title, name="Mountain Trail", original="山道",
                                    franchise=dict(english=title["name"], original="")))
        packed = self.check(job, raw)
        self.assertEqual(len(packed["terms"][-1]["c"]), 2)
        expected = sol._validate(job, raw)
        self.assertEqual(expected["rejected"], {})
        for blank in ("", " \t "):
            with self.subTest(blank=blank):
                packet = deepcopy(packed)
                for term in packet["terms"]:
                    if len(term["n"]) == 1:
                        term["n"].append(blank)
                expanded = wire.decode(job, packet)
                self.assertEqual(expanded, raw)
                self.assertEqual(sol._validate(job, expanded), expected)
                self.assertEqual(wire.encode(job, expanded), packed)

    def test_blank_original_does_not_relax_name_or_citation_checks(self):
        job, raw = self.direct()
        first, second, third = wire.encode(job, raw)["terms"]
        invalid = [[], [""], ["  ", "暁"], ["", ""], [None, ""], ["Aube", None],
                   ["Aube", 1], ["Aube", "", ""], "Aube"]
        child, = first["c"]
        bad_id = dict(child, r=[["targeted", 99]])
        malformed = dict(child, r=[["targeted"]])
        packet = dict(terms=[dict(second, n=n) for n in invalid] + [
            dict(first, n=[first["n"][0], ""], c=[bad_id, child, malformed]), second, third])
        result = sol._validate(job, wire.decode(job, packet))
        self.assertEqual(result["claims"], sol._validate(job, raw)["claims"])
        self.assertEqual(result["rejected"], {"finding-shape": len(invalid) + 1, "unknown-id": 1})

    def test_pre_fix_rejection_cannot_shadow_a_new_response(self):
        job, raw = self.direct()
        packet = wire.encode(job, raw)
        first = packet["terms"][0]
        first["n"].append("")
        legacy = dict(findings=[{"_wire_term": first}, *raw["findings"][1:]])
        with patch.object(wire, "TERM_VERSION", "written-sol-terms-1"), \
                patch.object(sol, "_codex", return_value=legacy):
            self.assertEqual(sol._read(job, self.cache)["rejected"], {"finding-shape": 1})
            previous = self.cache / (sol._request_key(job)[0] + ".json")
            saved = previous.read_bytes()
        with patch.object(sol, "_run_codex", return_value=packet) as send:
            expected = sol._validate(job, raw)
            self.assertEqual(sol._read(job, self.cache), expected)
            self.assertEqual(sol._read(job, self.cache), expected)
            send.assert_called_once()
        self.assertEqual(previous.read_bytes(), saved)

    def test_no_fallback_to_older_or_malformed_envelope(self):
        job, raw = self.direct()
        for wrong in (raw, None, {"f": []}, {"terms": {}}, {"c": []}, {"f": {}, "o": []}, {"f": [], "o": []}, {"f": None},
                      {"f": [], "keep": []}):
            with self.assertRaisesRegex(ValueError, "invalid-wire-envelope"):
                wire.decode(job, wrong)
        for wrong in (None, {"claims": []}, {"findings": {}}, dict(raw, other=[])):
            with self.assertRaisesRegex(ValueError, "invalid-response-envelope"):
                sol._validate(job, wrong)
        with self.assertRaisesRegex(ValueError, "unique"):
            sol._validate(replace(job, cards=[self.cards[0]]*2), raw)

    def test_only_rejected_slots_are_lost(self):
        job, raw = self.direct()
        term, *rest = self.check(job, raw)["terms"]
        first, = term["c"]
        invalid = [dict(first, extra=[]), dict(first, s=None), dict(first, s=["foo"]*6),
                   dict(first, t="unknown"), dict(first, s=[3]), None, {},
                   *(dict(first, r=r) for r in [
                       [], [[]], [["targeted"]], [["targeted", 3, 3]], [["targeted", 0]],
                       [["targeted", 4]], [["targeted", True]], [["fictional", 1]],
                       [["diagnostic", 1], ["enjoyment_indirect", 2]]])]
        packed = dict(terms=[dict(term, c=[first, *invalid]), *rest])
        expanded = wire.decode(job, packed)
        self.assertEqual(wire.encode(job, expanded), packed)
        with patch.object(sol, "_run_codex", return_value=packed) as send:
            result = sol._read(job, self.cache)
            self.assertEqual(sol._read(job, self.cache), result)
            send.assert_called_once()
        self.assertEqual(result["claims"], sol._validate(job, raw)["claims"])
        self.assertEqual(sum(result["rejected"].values()), len(invalid))
        self.assertEqual(result["missing"], 0)
        saved = sol.recall.load(self.cache / (sol._request_key(job)[0]+".json"))
        self.assertEqual(saved["response"], expanded)
        direct_claims.bind(job, result, saved)
        item = result["items"][1]
        self.assertEqual(item["slot"], 2 + len(invalid))
        expected = [saved["request"], saved["response_sha256"], 2 + len(invalid), self.cards[:2]]
        self.assertEqual(item["entry"]["panel"], direct_claims._digest(expected))
        # Changing a rejected row still invalidates the response signature.
        self.assertNotEqual(saved["response_sha256"], direct_claims._digest(raw))
        self.assertEqual(saved["response_sha256"], direct_claims._digest(expanded))

    def test_global_keeps_single_family_and_rejects_out_of_packet_readings(self):
        _, raw = self.direct()
        job = direct_claims.investigation([dict(r, source=s) for r,s in zip(
            self.cards, ("apple_calendar", "google_calendar", "amazon"))])
        first, second, third = raw["findings"]
        bad = dict(second, evidence=[dict(role="targeted", ids=[99])])
        result = sol._validate(job, dict(findings=[second, first, bad, third]))
        self.assertEqual(result["rejected"], {"unknown-id": 1})
        self.assertEqual([i["slot"] for i in result["items"]], [1, 2, 4])
        self.assertEqual([c["ids"] for c in result["claims"]], [["a","b"], ["b","a","c"], ["a","c"]])

    def test_observation_envelope_requires_every_id_once_and_allows_explicit_abstention(self):
        job, _ = self.direct("vision")
        notes = [[1, "Atelier"], [2, "手工"], [3, "Unresolved"]]
        result = sol._validate(job, wire.decode(job, dict(o=notes)))
        self.assertEqual(result["observations"], {"a": "Atelier", "b": "手工", "c": "unresolved"})
        self.assertEqual((result["missing"], result["claims"], result["items"]), (0, [], []))
        for incorrect in ([], [[3, "  "]], [[3, None]], [[4, "Atelier"]], [[]],
                          [[3, "手工"], [3, "Atelier"]], [[3, "手工"], [3, "手工"]]):
            with self.subTest(incorrect=incorrect):
                packed = dict(o=notes[:2] + incorrect)
                expanded = wire.decode(job, packed)
                self.assertEqual(wire.encode(job, expanded), packed)
                with self.assertRaises(ValueError):
                    sol._validate(job, expanded)
        with self.assertRaisesRegex(ValueError, "invalid-wire-envelope"):
            wire.decode(job, dict(o=notes, f=[]))
