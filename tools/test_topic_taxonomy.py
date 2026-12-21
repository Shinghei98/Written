"""Offline tests. The corpus and model are replaced with synthetic data."""
from unittest import TestCase

import role_questions
import topic_taxonomy as tx


def evidence(n, refs, **ratings):
    scores = {key:"high" for key in tx.DIMENSIONS}
    scores.update(rival="low")
    scores.update(ratings)
    return dict(id=n, refs=refs, dimensions=scores, signal="targeted",
                survives=True, basis="Distinct study choices", reason="Sought out a course",
                removal="The other courses remain.", rival="Work assignment")


class Taxonomy(TestCase):
    def test_broader_card_gates_independent_child(self):
        profile = [dict(id="c",subject="marine ecology",parents=["ecology"],topic_status="ask"),
                   dict(id="p",subject="ecology",parents=[],topic_status="ask")]
        deck=[dict(claim_ids=[n],category="topic",id=n) for n in ("c","p")]
        gated=tx.gate_topics(profile,deck)
        self.assertEqual(gated[1]["requires_yes"],"p")
        for answer in ("neutral","no","yes"):
            state=role_questions.review_state(gated,{"p":answer})
            self.assertEqual([q["id"] for q in state["questions"]],["c"] if answer=="yes" else [])
            self.assertFalse(state["details"])
