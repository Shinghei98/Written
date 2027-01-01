"""Offline Origin tests. No personal records, external models or database."""
import unittest
from unittest.mock import Mock, patch

import origin_match as origin
from written_ontology import observation_rows


def report(value, source="chatgpt"):
    return dict(source=source, action="Unverified AI interpretation", id="assistant",
                context="CanarySecret. " + value + " ## 2. Other details")


def childhood(city):
    return dict(source="apple_calendar", action="Scheduled entry", id="calendar",
                context="I grew up in " + city)


class OriginTests(unittest.TestCase):
    def setUp(self):
        self.guard = Mock()
        self.read = Mock(return_value=dict(city="São Paulo", country="BR", citations=[1]))
        model = patch.object(origin.sol, "_run_codex", self.read)
        model.start()
        self.addCleanup(model.stop)
        self.inputs = [report("Hometown: [Sao Paulo | BR | educated guess]"), childhood("São Paulo")]

    def test_private_agreement_requires_two_sources_for_either_label(self):
        for provider in ("claude", "chatgpt", "gemini", "muse"):
            for basis in ("educated guess", "stated"):
                with self.subTest(provider=provider, basis=basis):
                    result = origin.agreed_city([report(f"**Hometown:** [SAO PAULO | br | {basis}]", provider),
                                                 childhood("São Paulo")], self.guard)
                    self.assertEqual(result, origin.Origin("São Paulo", "BR"))
        self.assertEqual(self.guard.call_count, 8)
        self.assertEqual(self.read.call_count, 8)
        self.assertEqual(self.read.call_args.kwargs["model"], origin.sol.MODEL)
        self.assertLessEqual(self.read.call_args.kwargs["timeout"], 45)

    def test_changing_assistant_answer_cannot_change_blind_prompt(self):
        prompts = set()
        for name, country in (("Sao Paulo", "BR"), ("Lima", "PE"), ("Sao Paulo", "PT")):
            evidence = [report(f"Hometown: [{name} | {country} | educated guess]"), childhood("São Paulo"),
                        dict(source="gemini", action="said", context="I grew up in Lima", id="conversation")]
            matched = origin.agreed_city(evidence, self.guard)
            self.assertEqual(matched, origin.Origin("São Paulo", "BR") if country == "BR" else None)
            text, _, images = self.read.call_args.args
            self.assertFalse(images)
            self.assertNotIn("CanarySecret", text)
            self.assertNotIn("Lima", text)
            prompts.add(text)
        self.assertEqual(len(prompts), 1)

    def test_sticker_answer_is_absent_from_general_investigation(self):
        item = report("**Hometown:** [São Paulo | BR | educated guess]")
        item.update(date=None, event=None)
        packet = observation_rows.packet([item])
        self.assertNotIn("São Paulo", str(packet))
        self.assertIn("CanarySecret", str(packet))
        self.assertNotIn("Hometown", observation_rows.grounding_text(item))
        self.assertIsNotNone(origin.assistant_pick(item["context"]))

    def test_missing_unlabeled_malformed_or_conflicting_answer_does_not_send(self):
        for field in ("", "Hometown: São Paulo", "Hometown: [city | CC | stated]",
                      "Hometown: [São Paulo | ZZ | stated]", "Hometown: [São Paulo | BR | maybe]",
                      "Hometown: [São Paulo | BR | stated] Hometown: [Lima | PE | educated guess]",
                      "Hometown: [São Paulo 123 | BR | stated]"):
            self.assertIsNone(origin.agreed_city([report(field), childhood("São Paulo")], self.guard))
        for e in ([], self.inputs[:1], self.inputs[1:], self.inputs + self.inputs[:1]):
            self.assertIsNone(origin.agreed_city(e, self.guard))
        self.guard.assert_not_called()
        self.read.assert_not_called()

    def test_bad_reply_or_abstention_skips_stamp(self):
        for raw in (None, {}, [], dict(city="", country="", citations=[]),
                    dict(city="São Paulo", country="BR", citations=[]),
                    dict(city="São Paulo", country="BR", citations=[2]),
                    dict(city="Sao Paolo", country="BR", citations=[1]),
                    dict(city="São Paulo", country="BR", citations=[True])):
            self.read.return_value = raw
            self.assertIsNone(origin.agreed_city(self.inputs, self.guard))
        self.read.side_effect = origin.sol.AnalysisError("reader-timeout")
        self.assertIsNone(origin.agreed_city(self.inputs, self.guard))

    def test_source_guard_remains_mandatory(self):
        self.guard.side_effect = RuntimeError("source withdrawn")
        with self.assertRaisesRegex(RuntimeError, "withdrawn"):
            origin.agreed_city(self.inputs, self.guard)
        self.read.assert_not_called()
