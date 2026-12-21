"""Small fictional comparisons with no private files or model requests."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import compare_roles as roles
from concept_replay import recall, write
from concise_profile import digest


def claim(n, label, primary, detail=()):
    return dict(id=f"p{n}", rank=n, label=label, kind="experience", reason="Synthetic.",
                confidence="tentative", score=30, source_count=1, primary=list(primary),
                detail=list(detail), ids=[f"e{i}" for i in (*primary, *detail)])


class Roles(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.work = [base/s for s in ("snapshot", "old", "dest", "earlier", "report")]
        _, old, dest, earlier, report = self.work
        self.prior = base/"prior"
        self.labels = base/"labels.json"
        cards = [dict(id=f"e{i}", event=f"outing{i}") for i in range(1, 5)]
        original = [dict(label=f"Signal {i}", ids=[f"e{i}"]) for i in range(1, 5)]
        question = dict(id="q", question="Have you ever Sang in a choir?", category="occasion",
                        evidence_ids=["e1"], claim_ids=["p1"], reason="An open question.")
        self.text = "Have you ever sung in a choir?"
        anchors = dict(questions=[dict(question, question=self.text)])
        self.enterContext(patch.object(roles.cr, "snapshot", return_value=(cards, None)))
        self.enterContext(patch.object(roles.cr, "baseline", return_value=anchors))
        before = [claim(1, "Choir", [1])]
        after = [claim(1, "Choir", [1], [2]), claim(2, "Festival", [2, 3])]
        for path, rows, deck in ((old, original, []), (self.prior, before, [question]),
                                 (dest, after, [dict(question, question=self.text)])):
            write(path/"new.json", dict(claims=rows, questions=deck))
            write(path/"profile.json", rows)
            write(path/"freeze.json", dict(input=digest(cards), output=recall.sha(path/"new.json"),
                  claims=digest(original), artifacts={"profile.json": recall.sha(path/"profile.json")}))
        write(earlier/"matched.json", dict(previous=[dict(number=1, question=self.text,
              status="Reworded", target=1, new_text=question["question"], reason="Inflection.")]))
        write(earlier/"changes.json", {})
        signed = [old/"new.json", self.prior/"new.json", earlier/"matched.json", earlier/"changes.json"]
        write(earlier/"lock.json", {str(p.resolve()): recall.sha(p) for p in signed})
        for path in (earlier, report):
            write(path/"display.json", {"q": self.text})

    def align(self):
        roles.align(*self.work, Path("inventory"), self.prior)

    def grade(self):
        return roles.grade(*self.work, self.labels, None, self.prior)

    def test_blind_matching_and_grading(self):
        self.align()
        self.assertFalse(self.labels.exists())
        write(self.labels, [dict(number=1, decision="Keep", question=self.text, cohort="fictional")])
        self.assertEqual(self.grade(), {"Both": 1})
        report = recall.load(self.work[-1]/"report.json")
        self.assertEqual(report["judgments"][0]["previous_text"], self.text)
        self.assertEqual(report["changes"][0]["question"], self.text)
        self.assertEqual(report["changes"][0]["status"], "Same")
        self.assertEqual(report["prior_profile"][0]["target"], 1)
        self.assertEqual([r["status"] for r in report["original"]],
                         ["Retained", "Multiple roles", "Merged", "Evidence only"])
        multiple = report["original"][1]
        self.assertEqual(multiple["target"], 2)
        self.assertIn("Primary #2", multiple["new_text"])
        self.assertIn("Detail #1", multiple["new_text"])

    def test_reworded_refocused_and_unmatched_prior_claims(self):
        before = [dict(label=f"Prior {n}") for n in range(3)]
        after = [dict(label="New", rank=1)]
        mapping = {1: (1, "equivalent"), 2: (1, "narrower"), 3: (0, "none")}
        with patch.object(roles.previous, "exact_match", return_value=mapping):
            rows = roles._profile_changes(before, after, self.work[-1])
        self.assertEqual([(r["status"], r["target"]) for r in rows],
                         [("Reworded", 1), ("Refocused", 1), ("No match", None)])

    def test_invalid_surface_raises_before_alignment(self):
        write(self.work[-1]/"display.json", {"q": "Have you ever sung in a band?"})
        with self.assertRaisesRegex(ValueError, "display inventory"):
            self.align()

    def test_signed_inputs_checked_before_judgments(self):
        self.align()
        _, old, dest, earlier, report = self.work
        for path in [old/"new.json", self.prior/"new.json", dest/"new.json", earlier/"matched.json",
                     earlier/"display.json", report/"display.json", report/"claim-changes.json",
                     report/"changes.json", report/"matched.json", dest/"profile.json"]:
            with self.subTest(path=path):
                content = path.read_bytes()
                path.write_bytes(content + b" ")
                with self.assertRaises(ValueError):
                    self.grade()  # No labels file exists. Opening it would fail this test.
                path.write_bytes(content)
