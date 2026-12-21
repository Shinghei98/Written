"""Unrelated synthetic concepts only. No model, files from a participant, or network."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import role_profile as rp
import concise_questions as cq
from test_concise_questions import claim, group


def candidate(n, subject, refs, category="activity", *, certainty="unresolved", value="useful"):
    return dict(input=dict(category=category, subject=subject, members=refs),
                value=dict(id=n, value=value, reason="A recognizable pursuit."),
                support=dict(id=n, decision=certainty, category=category, subject=subject,
                             reason="Supplies and an unfinished work.", refs=refs))


class Roles(TestCase):
    def setUp(self):
        self.rows = [claim(1, "Ceramics"), claim(2, "Studio tools"), claim(3, "Exhibition")]
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.dest = Path(self.folder.name)

    def test_two_packets_and_two_relationships(self):
        art = dict(input=group("Ceramics", "topic",1), support=None,
                   value=dict(value="useful",reason="Voluntary interest"))
        pool = rp.admitted([candidate(1,"wheel throwing",[1,2]), art])
        profile = rp.project(self.rows, pool, [])
        self.assertEqual(len(profile), 2)
        by_role = {c["category"]: c for c in profile}
        self.assertEqual(by_role["activity"]["ids"], ["e1","e2"])
        self.assertEqual(by_role["topic"]["ids"], ["e1"])
        self.assertTrue(by_role["activity"]["needs_verification"])
        self.assertFalse(by_role["topic"]["needs_verification"])

    def test_alias_cannot_consume_other_role_or_inflate_confidence(self):
        pool = rp.admitted([candidate(1,"wheel throwing",[1,2]),
                            candidate(2,"throwing clay",[2,3])])
        c, = rp.project(self.rows, pool, [[1,2]])
        self.assertEqual(c["confidence"], "tentative")
        self.assertEqual(sorted(c["ids"]), ["e1","e2","e3"])
        pool[1]["category"] = "occasion"
        with self.assertRaises(ValueError):
            rp.project(self.rows, pool, [[1,2]])

    def test_unknown_participation_and_unsupported_participation_are_different(self):
        cases = [candidate(1,"kayaking",[1]), candidate(2,"photography",[2],certainty="unsupported"),
                 candidate(3,"filing forms",[3],value="detail")]
        result = rp.admitted(cases)
        self.assertEqual([g["subject"] for g in result], ["kayaking"])

    def test_preserves_title_punctuation_without_accepting_injected_questions(self):
        self.assertEqual(cq.wording(dict(category="screen",subject="Encore!"), titles=True)[0],
                         "Have you ever watched Encore!?")
        self.assertIsNone(cq.wording(dict(category="game",subject="Fake? Another?"), titles=True))
