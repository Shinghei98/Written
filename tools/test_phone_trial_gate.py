from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import phone_trial_gate as gate
import swipe_receipts as sr
from incremental_sol import Session


class FreshTrials(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = None
        self.db.execute.return_value.fetchall.return_value = []
        self.fresh = {("g","v"): "global"}
        self.proof = dict(stage="sealed", model=gate.MODEL, implementation=sr.IMPLEMENTATION,
                          revision="revision", prediction_sha256="report", deck_sha256="deck",
                          ontology={"selection_version": gate.POLICY},
                          structure={"action":"single","rule":"one_target"},
                          request_sha256="g",response_sha256="v")

    def test_empty_includes_even_inaccessible_questions(self):
        gate.before_start(self.db,"owner",self.path)
        with patch.object(gate, "inventory", return_value=[1]), self.assertRaises(ValueError):
            gate.before_start(self.db, "owner", self.path)
        (self.path/"previous").mkdir()
        with self.assertRaises(ValueError):
            gate.before_start(self.db,"owner",self.path)

    def test_pending_job_blocks_a_new_trial(self):
        self.db.execute.return_value.fetchone.return_value = (1,)
        with self.assertRaisesRegex(ValueError,"earlier job"):
            gate.before_start(self.db,"owner",self.path)

    def test_fresh_review_requires_a_single_current_global_response(self):
        self.assertEqual(gate.validate_review(self.proof, self.fresh), ("g", "v"))
        for fresh in ({}, {("g","v"):"source"}, {**self.fresh, ("r","s"):"global"}):
            with self.assertRaises(ValueError):
                gate.validate_review(self.proof, fresh)
        for changes in (dict(implementation="old"),dict(response_sha256="other"),dict(ontology={}),
                        dict(additional_reviews=[]),dict(stage="preview"),dict(stage="refresh"),
                        dict(additional_reviews=[dict(request="r",response="other")]),
                        dict(_refresh=True),dict(structure=None)):
            with self.assertRaises(ValueError):
                gate.validate_review(dict(self.proof,**changes),self.fresh)

    def test_authenticated_cache_membership(self):
        session = Session(self.path,b"a"*32)
        raw = dict(findings=[])
        def save(name, raw=raw, **changes):
            row = dict(model=gate.MODEL, request=sr.digest(name), response=raw, task="fusion",
                       ontology=gate.DIRECT, response_sha256=sr.digest(raw))
            row.update(changes)
            session._put(name + ".json", row)
        save("source", task="discover")
        save("observation", dict(observations=[]), task="observe")
        save("legacy", dict(keep=[1], findings=[]))
        save("legacy-version", ontology="global-investigation-v1")
        save("wrong-model", model="other")
        save("wrong-hash", response_sha256=sr.digest("other"))
        save("no-request", request=None)
        self.assertFalse(gate.fresh_reviews(session))
        save("global")
        self.assertEqual(gate.fresh_reviews(session), {(sr.digest("global"),sr.digest(raw)): "global"})
        self.assertFalse(gate.fresh_reviews(Session(self.path,b"b"*32)))
        session.ontology = "legacy"
        with self.assertRaises(ValueError):
            gate.fresh_reviews(session)

    def test_handoff_counts_playable_not_stored(self):
        old = "old"
        pending = [("new",str(n),"question",self.proof) for n in range(32)]
        rows = [(str(n),f"C{n}",False) for n in range(30)]
        self.enterContext(patch.object(gate,"inventory",return_value=pending))
        self.enterContext(patch.object(sr,"verify"))
        def run(available, batch="new"):
            self.db.execute.return_value.fetchall.return_value = available
            self.db.execute.return_value.fetchone.return_value = (len(available),)
            return gate.before_handoff(self.db,"owner",batch,self.fresh,previous_import=old)
        self.assertEqual(run(rows),30)
        for size in (1, 29):
            with self.assertRaises(ValueError):
                run(rows[:size])
        with self.assertRaises(ValueError):
            run(rows,old)
        for bad in ([],rows+[rows[0]],rows+[("31","C31",True)]):
            with self.assertRaises(ValueError):
                run(bad)
        pending.append(("new", "32", "question", dict(self.proof, deck_sha256="other")))
        with self.assertRaisesRegex(ValueError, "one complete sealed deck"):
            run(rows)
