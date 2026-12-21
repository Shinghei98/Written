"""Frozen card fixtures and integrity checks."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

import concise_profile as cp
from concise_wording import permitted


def claim(n, label):
    return dict(rank=n, id=f"c{n}", label=label, reason=f"Independent evidence for {label}.",
                alternative="A gift", confidence="tentative", kind="interest", sources=["photos"],
                area="arts", event_count=1, score=40, ids=[f"e{n}"], parent_id=None,
                answer="WITHHELD", question="WITHHELD", notes="WITHHELD")


def group(label, category, *refs, detail=()):
    return dict(subject=label, category=category, primary=list(refs), detail=list(detail),
                reason="Fictional event.", confidence="tentative")


def choice(n, follow=False, genre=0):
    return dict(id=n, follow_up=follow, after_genre=genre, why="Ask about the choice.")


class Compact(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name)/"src"
        self.dest = Path(tmp.name)/"result"
        self.rows = [claim(1,"weaving"), claim(2,"fabric loom"), claim(3,"Porto"),
                     claim(4,"old bridge"), claim(5,"wallpaper pattern")]
        cp.cr.write(self.src/"3-ranked.json", self.rows)
        cp.cr.write(self.src/"freeze.json", dict(input="snapshot", ranked=len(self.rows),
                    artifacts={"3-ranked.json":cp.cr.recall.sha(self.src/"3-ranked.json")}))

    def test_tamper_fails_before_reader(self):
        cp.cr.write(self.src/"3-ranked.json",self.rows[:-1])
        with self.assertRaises(ValueError):
            cp.frozen(self.src)

    def test_wording_can_correct_inflection_but_not_subject(self):
        self.assertTrue(permitted("Have you ever Sang in a choir?",
                                  "Have you ever sung in a choir?", "occasion"))
        self.assertFalse(permitted("Have you ever Sang in a choir?",
                                   "Have you ever sung in a group?", "occasion"))
        self.assertFalse(permitted("Do you like folk?", "Do you like funk?", "genre"))
