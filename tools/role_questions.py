"""Read answered and pending cards from a sealed role deck."""
from __future__ import annotations
import conditional_questions as delivery
import role_profile as rp
import topic_interests as topics
from written_ontology.sol_pipeline import MODEL

VERSION = "role-deck-v4"


def review_state(questions, answers):
    """A swipe changes the available follow-ups only."""
    return dict(questions=delivery.visible_questions(questions, answers),
                details=delivery.linked_details(questions, answers))
