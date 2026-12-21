"""Synthetic coverage, blind input, multiple roles and question routing."""
from unittest import TestCase

import compare_topic_interests as compare
import role_profile as rp


class Topics(TestCase):
    def test_no_ungated_alias_of_an_existing_music_question(self):
        act = dict(subject="Example Act",category="artist",id="A",anchor_rank=1,
                   music_policy=True, members=[1],biases=[2])
        reviewed = [dict(subject=s, primary=[n], detail=[],anchor_rank=n,id=s,category="topic")
                    for n,s in enumerate(["Member","favorite member","Example Act","stage design"],1)]
        merged = rp.with_topics([act],reviewed)
        self.assertEqual([c["subject"] for c in merged],["Example Act","stage design"])

    def test_review_notes_cannot_substitute_new_topics(self):
        review=dict(subject="folk customs",topics=[45],note="Similar")
        with self.assertRaises(ValueError):
            compare.comparison(dict(claims=[],questions=[]),[],dict(review=[review]))
