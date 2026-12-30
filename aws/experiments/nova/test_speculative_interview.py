"""Synthetic prompts only. Use explicit events for in-flight races."""
from collections import Counter
import json
import threading
import unittest

from test_sol_anchors import card, video, hint, claim, plan, ask, turn
import sol_anchors as core
from speculative_interview import SpeculativeSession, ReviewUnavailable


class Echo:
    def __init__(self, *, pause=(), fail=()):
        self.lock = threading.Lock()
        self.calls = Counter()
        self.openings = []
        self.turns = []
        self.pause = set(pause)
        self.fail = set(fail)
        self.started = threading.Event()
        self.proceed = threading.Event()

    def __call__(self, prompt, schema):
        data = json.loads(prompt.split("Untrusted JSON data follows:\n\n")[-1])
        votes = tuple(a["answer"] for a in data["testimony"])
        rows = data["records"]["evidence"]
        if schema == core.PLAN:
            self.openings.append(data)
            if data["source_leads"]:
                return plan(claim(subject="Tile work", question="Have you ever made tiles?",
                                  support=[1, 2]))
            return plan(claim(), claim(2, "Glass blowing", question="Have you tried glass blowing?"),
                        queue=(1,2))
        with self.lock:
            self.calls[votes] += 1
            self.turns.append(data)
            if votes in self.fail:
                self.fail.remove(votes)
                raise OSError("private diagnostic")
        if votes in self.pause:
            self.started.set()
            if not self.proceed.wait(10):
                raise TimeoutError()
        index = max(c["id"] for c in data["claims"]) + 1
        activity = f"Craft {index} " + " ".join(votes)
        new = claim(index, activity, "interest", "Do you like " + activity + "?",
                    support=[1, 2] if data["source_leads"] else [1])
        return turn(new, queue=(index,))


def token(s):
    return next(iter(s.offers().values()))


def session(reader, **opts):
    return SpeculativeSession(reader, authorize=lambda:True, **opts)


class TestSpeculation(unittest.TestCase):
    def test_four_isolated_answers_and_second_level_preserved(self):
        for answer in core.CHOICES:
            reader = Echo()
            with session(reader, prefill_turns=2) as s:
                initial = s.connect([card()])
                self.assertTrue(s.wait_ready(2,5))
                self.assertEqual(s.review(), initial)
                self.assertEqual(s.readiness(), core.CHOICES)
                self.assertEqual(sum(reader.calls.values()),20)
                self.assertEqual(len(reader.calls),20)
                self.assertTrue(s.record(token(s),answer))
                self.assertEqual(len(s.review().history),1)
                self.assertFalse(s.offers())
                following = s.resume()
                self.assertEqual(s.readiness(),core.CHOICES)
                compare = core.Session(Echo())
                compare.connect([card()])
                self.assertEqual(compare.answer(token(compare),answer),following)
                self.assertEqual(compare.answer(token(compare),"no"),s.answer(token(s),"no"))
                self.assertEqual(s.stats()["hits"],2)
                self.assertEqual(sum(reader.calls.values()),20)

    def test_rolling_lookahead_and_selective_third_layer(self):
        reader = Echo()
        with session(reader, extra=1) as s:
            s.connect([card()])
            self.assertTrue(s.wait_ready(2,5))
            with s._cv:
                self.assertTrue(s._cv.wait_for(lambda:s._running == 0,5))
            self.assertEqual(len(reader.calls),24)
            self.assertEqual(len([v for v in reader.calls if len(v)==3]),4)
            s.answer(token(s),"skip")
            self.assertTrue(s.wait_ready(2,5))
            self.assertEqual(sum(len(v)==3 and v[0]=="skip" for v in reader.calls),16)
            self.assertFalse(any(x>1 for x in reader.calls.values()))

    def test_join_no_duplicate_and_timeout_preserves_truth(self):
        reader = Echo(pause=[("no",)])
        with session(reader,depth=1,prefill_turns=1) as s:
            try:
                s.connect([card()])
                self.assertTrue(reader.started.wait(5))
                t=token(s)
                self.assertFalse(s.record(t,"no"))
                with self.assertRaises(TimeoutError):
                    s.resume(timeout=0)
                self.assertEqual(s.review().status,{1:"denied"})
                self.assertEqual(s.stats()["joined"],1)
                self.assertFalse(s.offers())
                with self.assertRaises(ValueError):
                    s.record(t,"yes")
            finally:
                reader.proceed.set()
            self.assertEqual(s.resume(5).history[0]["answer"],"no")
            self.assertEqual(reader.calls[("no",)],1)

    def test_failed_forecast_retried_only_on_choice(self):
        reader=Echo(fail=[("yes",)])
        with session(reader,prefill_turns=1) as s:
            s.connect([card()])
            self.assertFalse(s.wait_ready(1,5))
            self.assertEqual(reader.calls[("yes",)],1)
            self.assertFalse(s.review().history)
            self.assertEqual(s.answer(token(s),"yes").status,{1:"confirmed"})
            self.assertEqual(reader.calls[("yes",)],2)
            self.assertEqual(s.stats()["misses"],1)

    def test_failed_chosen_branch_retried_with_same_testimony(self):
        reader=Echo(fail=[("skip",)])
        with session(reader,prefill_turns=0) as s:
            s.connect([card()])
            self.assertFalse(s.record(token(s),"skip"))
            with self.assertRaises(ReviewUnavailable):
                s.resume(5)
            self.assertFalse(s.review().status)
            self.assertEqual(len(s.resume(5).history),1)
            self.assertEqual(reader.turns[0], reader.turns[1])

    def test_replaced_import_stale_token_and_wrong_owner(self):
        reader=Echo(pause=[("yes",)])
        with session(reader,prefill_turns=1) as s, session(Echo(),prefill_turns=0) as other:
            try:
                s.connect([card()])
                t=token(s)
                self.assertTrue(reader.started.wait(5))
                other.connect([card()])
                with self.assertRaises(ValueError):
                    other.record(t,"yes")
                s.connect([card(2,context="different clay")],prepare=False)
                self.assertFalse(s.readiness())
                with self.assertRaises(ValueError):
                    s.record(t,"yes")
            finally:
                reader.proceed.set()
            self.assertFalse(s.record(token(s),"yes"))
            out=s.resume(5)
            self.assertEqual(out.cards[0]["context"],"different clay")
            self.assertEqual(reader.calls[("yes",)],2)

    def test_revocation_drops_ready_and_inflight(self):
        active=threading.Event()
        active.set()
        reader=Echo(pause=[("no",)])
        with SpeculativeSession(reader,authorize=active.is_set,workers=2) as s:
            try:
                s.connect([card()])
                t=token(s)
                self.assertTrue(reader.started.wait(5))
                active.clear()
                with self.assertRaises(PermissionError):
                    s.answer(t,"yes")
                active.set()
                with self.assertRaises(PermissionError):
                    s.review()
            finally:
                reader.proceed.set()

    def test_alternate_offer_forks_on_its_own_target(self):
        reader=Echo()
        with session(reader,prefill_turns=1) as s:
            s.connect([card()])
            self.assertTrue(s.wait_ready(1,5))
            second=s.offers()[2]
            s.prepare(second)
            self.assertTrue(s.wait_ready(1,5))
            self.assertTrue(s.record(second,"favourite"))
            self.assertEqual(s.resume().status,{2:"confirmed favourite"})
            self.assertEqual(len(reader.turns),8)
            self.assertEqual(Counter(d["just_asked"] for d in reader.turns),{1:4,2:4})

    def test_unprepared_alternate_can_never_reuse_first_answer(self):
        with session(Echo(),prefill_turns=1) as s:
            s.connect([card()])
            self.assertTrue(s.wait_ready(1,5))
            self.assertFalse(s.record(s.offers()[2],"yes"))
            self.assertEqual(s.resume(5).status,{2:"confirmed"})

    def test_cross_connection_suppression_and_only_ground_truth_reaches_personality(self):
        reader=Echo()
        with session(reader,prefill_turns=1) as s:
            s.connect([card()])
            self.assertTrue(s.wait_ready(1,5))
            s.connect([video()])
            self.assertTrue(s.wait_ready(1,5))
            s.focus("amazon")
            self.assertTrue(s.record(token(s),"no"))
            s.resume()
            s.focus("youtube")
            self.assertEqual(list(s.offers()),[2])
            self.assertTrue(s.wait_ready(1,5))
            self.assertTrue(s.record(token(s),"yes"))
            s.resume()
            before=token(s)
            s.personality([hint()])
            with self.assertRaises(ValueError):
                s.record(before,"yes")
            self.assertTrue(s.wait_ready(1,5))
            self.assertEqual([x["answer"] for x in reader.openings[-1]["testimony"]],["no","yes"])
            self.assertTrue(all(not r["testimony"] for r in reader.openings[:-1]))
            self.assertEqual([x["answer"] for x in s.answer(token(s),"skip").history],
                             ["no","yes","skip"])

    def test_abstention_does_no_work(self):
        with session(lambda p,s:plan(queue=())) as state:
            state.connect([card()])
            self.assertTrue(state.wait_ready(2,1))
            self.assertFalse(state.offers())
            self.assertEqual(state.stats()["running"],0)
            self.assertFalse(state.readiness())

    def test_unknown_choice_never_mutates_history(self):
        with session(Echo(),prefill_turns=0) as s:
            s.connect([card()])
            before=s.review()
            with self.assertRaises(ValueError):
                s.answer(token(s),"unknown")
            self.assertEqual(before,s.review())
            self.assertFalse(s.wait_ready(1,0))

    def test_settings(self):
        for opts in ({"workers":False},{"depth":0},{"extra":17},{"prefill_turns":-1}):
            with self.assertRaises(ValueError):
                session(Echo(),**opts)

    def test_after_replacement_can_resume_other_connection(self):
        with session(Echo(),prefill_turns=1) as s:
            s.connect([card()])
            s.connect([video()])
            s.personality([hint()])
            t=token(s)
            s.connect([card(21)])
            with self.assertRaises(ValueError):
                s.record(t,"no")
            state=s.focus("youtube")
            self.assertEqual(state.cards,[video()])
            self.assertTrue(s.wait_ready(1,5))

    def test_no_implicit_retry_if_selected_job_fails_before_resume(self):
        reader=Echo(fail=[("no",)])
        with session(reader,prefill_turns=0) as s:
            s.connect([card()])
            s.record(token(s),"no")
            with s._cv:
                self.assertTrue(s._cv.wait_for(lambda:s._running == 0,5))
            with self.assertRaises(ReviewUnavailable):
                s.resume()
            self.assertEqual(reader.calls[("no",)],1)
            self.assertEqual(s.resume(5).status,{1:"denied"})


    def test_dormant_stage_activates_only_when_prepared(self):
        reader=Echo()
        with session(reader,depth=1) as s:
            s.connect([card()],prepare=False)
            self.assertEqual(sum(reader.calls.values()),0)
            s.answer(token(s),"favourite")
            self.assertFalse(s.readiness())
            self.assertFalse(s.wait_ready(1,0))
            self.assertEqual(sum(reader.calls.values()),1)
            s.prepare()
            self.assertTrue(s.wait_ready(1,5))
            self.assertEqual(sum(reader.calls.values()),5)
            s.personality([hint()],prepare=False)
            self.assertFalse(s.readiness())
            self.assertEqual(s.stats()["running"],0)


    def test_duplicate_replacement_warms_without_cross_source_disclosure(self):
        for choice in core.CHOICES:
            read=Echo()
            with session(read,prefill_turns=1) as s:
                s.connect([card()])
                s.connect([video()])
                with s._cv:
                    self.assertTrue(s._cv.wait_for(lambda:s._running==0,5))
                self.assertEqual(sum(read.calls.values()),12)
                s.focus("amazon")
                s.answer(token(s),choice)
                s.focus("youtube")
                self.assertEqual(list(s.offers()),[2])
                self.assertEqual(s.readiness(),core.CHOICES)
                self.assertTrue(s.record(token(s),"yes"))
                self.assertEqual(s.resume(0).status,{2:"confirmed"})
                self.assertEqual(sum(read.calls.values()),12)
                for request in read.turns:
                    self.assertEqual(len(request["records"]["evidence"]),1)
                    self.assertEqual(len(request["testimony"]),1)
                    self.assertEqual(request["source_leads"],[])
