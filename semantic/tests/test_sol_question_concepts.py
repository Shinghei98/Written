import unittest

from written_ontology.question_concepts import concept_key, equivalent_groups, question_id


class ConceptIdentity(unittest.TestCase):
    def test_stable_across_delivery_formats(self):
        for a,b in (
            ("Do you like     Ceramics?", "Do you enjoy ceramics?"),
            ("Do you like Ｊａｚｚ?", "Are you interested in jazz?"),
            ("Have you ever been to Oslo?", "Have you visited Oslo?"),
            ("Have you ever learned to play the harp?", "Have you learned to play harp?"),
            ("Do you like O’Keeffe?", "Do you like O'Keeffe?"),
        ):
            self.assertEqual(concept_key(a), concept_key(b))
            self.assertRegex(concept_key(a), r"^C[0-9a-f]{32}$")

    def test_distinct_choices(self):
        questions = ["Do you like chess?", "Have you played chess?", "Have you seen chess?",
                     "Do you like chess openings?", "Do you like C++?", "Do you like C#?",
                     "Do you like C?", "Do you like York?", "Have you visited York?",
                     "Have you visited New York?", "Have you studied chess?"]
        self.assertEqual(len(set(map(concept_key,questions))),len(questions))

    def test_unverified_peer_and_mixed_actions_rejected(self):
        a,b = "Have you ever made pottery?", "Have you ever bought pottery?"
        for peer in [b, "Have you ever made prints?"]:
            q = dict(id=question_id(a), question=a, originals=[question_id(a),question_id(b)],
                     equivalent_questions=[peer])
            with self.assertRaises(ValueError):
                list(equivalent_groups([q]))
