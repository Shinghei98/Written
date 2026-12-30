"""Invented records and an injected reader. No account, network or answer keys."""
from copy import deepcopy
from unittest import TestCase
import json

import sol_anchors as interview


def card(i=1, source="amazon", action="Ordered", context="Stoneware clay"):
    return dict(id="local-private-"+str(i), source=source, action=action,
                context=context, date=None, event="item-"+str(i))


def claim(i=1, subject="Making pottery", relation="experience",
          question="Have you ever made pottery?", support=(1,), **kw):
    row = dict(id=i, form="activity", subject=subject, relation=relation,
               question=question, support=list(support), against=[], testimony=[],
               logic="Materials can indicate an attempt.", alternative="It could be a gift.")
    row.update(kw)
    return row


def habit(i=2):
    return claim(i, relation="habit", question="Do you regularly make pottery?")


def ask(i=1, other=()):
    return dict(target=i, kind="consolidation", clarifies=list(other), why="Check participation.")


def plan(*claims, queue=(1,)):
    return dict(claims=list(claims), anchors=[ask(i) for i in queue], note="")


def turn(*claims, queue=(), updates=()):
    return dict(changes=[dict(claim=i, effect="weakened", why="A less likely explanation.")
                         for i in updates], new_claims=list(claims),
                anchors=[ask(i) for i in queue], note="Reassessed.")


class Script:
    def __init__(self, *responses):
        self.remaining = list(responses)
        self.seen = []

    def __call__(self, prompt, schema):
        data = json.loads(prompt.split("Untrusted JSON data follows:\n\n")[-1])
        self.seen.append(data)
        result = self.remaining.pop(0)
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)


def video():
    return card(2, "youtube", "Liked video", "Wheel throwing tutorial")


def hint():
    return card(3, "chatgpt", "Unverified AI interpretation", "Craft")


class TestInterview(TestCase):
    def test_reject_before_read(self):
        read = Script()
        for rows in ([], [card(), video()], [card(), card()], [hint()],
                     [dict(card(), id=True)], [dict(card(), action="Hypothesis")],
                     [dict(card(), context="https://invalid.test")], [dict(card(), answer="yes")],
                     [dict(card(), source="location")], [dict(card(), source="health")]):
            with self.assertRaises(ValueError):
                interview.connect(rows, read)
        self.assertFalse(read.seen)

    def test_no_extra_metadata_or_injected_history(self):
        for field in ("global_phase", "prior", "leads"):
            with self.assertRaises(TypeError):
                interview.opening([card()], **{field:"false"})
        read = Script(plan(claim()))
        interview.connect([card()], read)
        self.assertNotIn("local-private", str(read.seen))
        self.assertEqual(read.seen[0]["testimony"], [])

    def test_bad_citations_do_not_become_questions(self):
        for c in (claim(support=[]), claim(support=[2]), claim(support=[1,1]),
                  claim(against=[1]), claim(testimony=[1]), claim(subject="x@example.net"),
                  claim(question="Why is this a hobby?"), claim(question="Have you? Do you?"),
                  claim(question="Do you like pottery?"), claim(support=[1.0])):
            stage = interview.connect([card()], Script(plan(c)))
            self.assertFalse(stage.offers())
            self.assertEqual(stage.review().rejected, 2)

    def test_invalid_reader_output(self):
        for p in (plan(claim(), claim()), dict(plan(claim()), extra="raw"),
                  plan(claim(relation="observer")), plan(claim(id=True))):
            with self.assertRaises(ValueError):
                interview.connect([card()], Script(p))

    def test_duplicate_ref_and_unsupported_habit(self):
        opening = plan(claim(), habit(), claim(3), queue=())
        opening["anchors"] = [ask(1,[1,2,2,3]), ask(1), ask(2), ask(3)]
        s = interview.connect([card()], Script(opening))
        self.assertEqual(list(s.offers()), [1])
        self.assertEqual(s.review().queue[0]["clarifies"], [2])
        self.assertEqual(len(s.review().claims), 2)

    def test_all_paths_are_fresh_reviews_and_never_cross(self):
        artifact = claim(3, "Glazing pottery", "interest", "Do you enjoy glazing pottery?")
        read = Script(plan(claim(), habit(), queue=(1,2)), *[
            turn(artifact, queue=(2,1,3), updates=(1,2)) for _ in interview.CHOICES])
        s = interview.connect([card()], read)
        token = s.offers()[1]
        for answer in interview.CHOICES:
            branch = s.answer(token, answer)
            yes = answer in ("yes","favourite")
            self.assertEqual(list(branch.offers()), [2,3] if yes else [3])
            self.assertEqual(len(branch.review().history), 1)
            self.assertEqual(read.seen[-1]["testimony"][0]["answer"], answer)
            self.assertEqual(branch.review().history[-1]["question"], claim()["question"])
            self.assertEqual(branch.review().status.get(1), dict(
                yes="confirmed", no="denied", favourite="confirmed favourite").get(answer))
            if answer == "skip":
                self.assertEqual(branch.review().status, {})
            else:
                self.assertEqual(branch.review().status[2], "weakened")
            with self.assertRaises(ValueError):
                branch.answer(token, "yes")
        self.assertEqual(s.review().history, [])
        self.assertEqual(len(read.seen), 5)

    def test_only_personal_experience_unlocks_same_activity(self):
        for c in (claim(1, relation="interest", question="Do you like making pottery?"),
                  claim(1, relation="context", question="Was the clay yours?"),
                  claim(1, "Glazing pottery", question="Have you ever glazed pottery?")):
            read = Script(plan(c), turn(habit(), queue=(2,)))
            s = interview.connect([card()], read)
            self.assertFalse(s.answer(s.offers()[1], "yes").offers())

    def test_reasons_are_not_independent_events(self):
        v = dict(card(2), event=card()["event"])
        result = interview.connect([card(),v], Script(plan(claim(against=[2]))))
        self.assertFalse(result.offers())

    def test_reply_cannot_rewrite_or_use_skipped_answers(self):
        read = Script(plan(claim()), turn(claim(2), claim(3,"Kiln work", testimony=[1]),
                                           queue=(1,2,3)))
        q = interview.connect([card()], read)
        self.assertFalse(q.answer(q.offers()[1], "skip").offers())

    def test_exact_context_only(self):
        c = claim(relation="context", question="Was this clay for you?")
        other = dict(c,id=2,support=[2])
        read = Script(plan(c, other), turn(queue=(1,2)))
        q = interview.connect([card(),card(2)],read)
        u = q.answer(q.offers()[1],"no")
        self.assertEqual(u.review().status, {1:"denied"})
        self.assertEqual(list(u.offers()), [2])

    def test_personality_cannot_corroborate(self):
        stages = [interview.connect([c], Script(plan(queue=()))) for c in (card(),video())]
        for refs in ([1,3],[2,3],[3],[1],[2]):
            g = interview.after_personality(stages,[hint()],Script(plan(claim(support=refs))))
            self.assertFalse(g.offers())
        g = interview.after_personality(stages,[hint()],Script(plan(claim(support=[1,2]))))
        self.assertTrue(g.offers())
        with self.assertRaises(ValueError):
            interview.after_personality(stages*2, [], Script())
        with self.assertRaises(ValueError):
            interview.after_personality(stages, [video()], Script())

    def test_global_testimony_reindexed_and_exact_denial_suppressed(self):
        for answer in interview.CHOICES:
            q = interview.connect([video()], Script(plan(claim()), turn()))
            answered = q.answer(q.offers()[1],answer)
            joint = claim(2, "Throwing on a wheel", "interest", "Do you enjoy throwing on a wheel?",
                          testimony=[1])
            read = Script(plan(claim(support=[1,2]), joint, queue=(1,2)))
            g = interview.after_personality([interview.connect([card()], Script(plan(claim()))),
                                              answered], [hint()], read)
            self.assertEqual(list(g.offers()), [2] if answer in ("favourite","yes") else [])
            self.assertEqual(read.seen[0]["testimony"][0]["support"], [2])
            self.assertEqual(read.seen[0]["source_leads"][1]["support"], [2])
            self.assertEqual(len(read.seen[0]["records"]["evidence"]), 3)

    def test_foreign_or_stale_offer(self):
        a,b = [interview.Session(Script(plan(claim()), turn())) for _ in range(2)]
        for s in (a,b):
            s.connect([card()])
        token = a.offers()[1]
        for choice in ("yes","random"):
            with self.assertRaises(ValueError):
                b.answer(token, choice)
        with self.assertRaises(ValueError):
            a.answer(token,"other")
        a.answer(token,"yes")
        with self.assertRaises(ValueError):
            a.answer(token,"yes")

    def test_sequential_connections_with_retry_and_replacement(self):
        read = Script(plan(claim()), OSError(), turn(), plan(claim()),
                      plan(claim(support=[1,2])),plan(claim()))
        s = interview.Session(read)
        s.connect([card()])
        token = s.offers()[1]
        with self.assertRaises(OSError):
            s.answer(token,"no")
        self.assertEqual(s.review().status, {1:"denied"})
        self.assertFalse(s.offers())
        s.resume()
        self.assertEqual(read.seen[1], read.seen[2])
        s.connect([video()])
        self.assertFalse(s.offers())
        self.assertFalse(read.seen[-1]["testimony"])
        self.assertEqual(len(read.seen[-1]["records"]["evidence"]),1)
        s.personality([hint()])
        self.assertEqual(len(read.seen[-1]["testimony"]),1)
        self.assertFalse(s.offers())
        s.connect([card(4)])
        self.assertTrue(s.offers())
        with self.assertRaises(ValueError):
            s.answer(token,"yes")

    def test_multi_turn_changes_unconfirmed_only(self):
        read = Script(plan(claim()), turn(dict(habit(),testimony=[1]),queue=(2,)),
                      turn(queue=(1,2),updates=(1,2)))
        s=interview.Session(read)
        s.connect([card()])
        s.answer(s.offers()[1],"favourite")
        z=s.answer(s.offers()[2],"no")
        self.assertEqual(z.status,{1:"confirmed favourite",2:"denied"})
        self.assertEqual([a["id"] for a in read.seen[-1]["testimony"]],[1,2])
        self.assertFalse(s.offers())

    def test_spectator_or_nonpersonal_question_cannot_unlock_activity(self):
        for q in ("Have you watched a video about kiln repair?", "Has your friend repaired a kiln?",
                  "Have you tried windsurfing?", "Have you never repaired a kiln?"):
            s = interview.connect([card()], Script(plan(claim(subject="Kiln repair",question=q))))
            self.assertFalse(s.offers())
        media = claim(subject="Northern Sun", question="Have you watched Northern Sun?", form="work")
        self.assertTrue(interview.connect([card()], Script(plan(media))).offers())

    def test_decline_blocks_reworded_activity_and_mislabeled_continuity(self):
        for choice in ("no","skip"):
            q = claim(subject="Kiln repair", question="Have you ever repaired a kiln?")
            same = claim(2, "Repairing kilns", question="Did you ever repair kilns?")
            habit = claim(3, "Repairing kilns", "interest", "Are you still repairing kilns?")
            yes = claim(4, "Kiln design", "interest", "Do you enjoy kiln design?")
            s = interview.connect([card()], Script(plan(q), turn(same,habit,yes,queue=(2,3,4))))
            self.assertEqual(list(s.answer(s.offers()[1],choice).offers()), [4])

    def test_no_mirror_or_context_as_second_connection(self):
        x = interview.connect([card(),card(4)],Script(plan(queue=())))
        y = interview.connect([dict(video(),event=card()["event"])],Script(plan(queue=())))
        g = interview.after_personality([x,y],[],Script(plan(claim(support=[1,2,3]))))
        self.assertFalse(g.offers())
        c = claim(relation="context",question="Did you order these tools for yourself?")
        x = interview.connect([card()],Script(plan(c),turn()))
        x = x.answer(x.offers()[1],"yes")
        self.assertEqual(interview.context_scope(x.review(),1),(card()["id"],))
        y = interview.connect([video()],Script(plan(queue=())))
        g = interview.after_personality([x,y],[],Script(plan(claim(support=[2],testimony=[1]))))
        self.assertFalse(g.offers())

    def test_context_no_needs_other_support_and_no_cross_action_tags(self):
        c = claim(relation="context",question="Was the clay for your own use?")
        outcome = turn(claim(2),queue=(2,))
        s = interview.connect([card()],Script(plan(c),outcome))
        u = s.answer(s.offers()[1],"no")
        self.assertFalse(u.offers())
        self.assertNotIn(2,u.review().status)
        sources = [interview.connect([row],Script(plan(queue=()))) for row in (card(),video())]
        g = interview.after_personality(sources,[],
            Script(plan(dict(c,support=[1,2])),turn()))
        self.assertEqual(interview.context_scope(g.answer(g.offers()[1],"yes").review(),1),())


    def test_context_denial_follows_event_without_overreaching(self):
        scope = claim(relation="context",question="Was the clay for you?")
        mirror = dict(card(2),event=card()["event"])
        for refs in ([1], [2], [1,2], [1,3]):
            s = interview.connect([card(),mirror,card(3)],Script(plan(scope),
                                  turn(claim(2,support=refs),queue=(2,))))
            self.assertEqual(bool(s.answer(s.offers()[1],"no").offers()),3 in refs)
        sources = [interview.connect([row],Script(plan(queue=()))) for row in (card(),video())]
        bridge = interview.after_personality(sources,[],
            Script(plan(dict(scope,support=[1,2])),turn(claim(2,support=[1,2]),queue=(2,))))
        self.assertTrue(bridge.answer(bridge.offers()[1],"no").offers())

    def test_different_roles_or_two_propositions(self):
        for q in ("Have you seen pottery videos?", "Have you bought a pottery kit?",
                  "Have you made pottery or hired a potter?"):
            s = interview.connect([card()], Script(plan(claim(question=q))))
            self.assertFalse(s.offers())
        c=claim(relation="interest",question="Do you make pottery weekly?")
        self.assertFalse(interview.connect([card()], Script(plan(c))).offers())

    def test_comparison_uses_independent_review_for_each_answer(self):
        from sol_anchor_replay import compare
        from sol_anchor_view import render, markdown
        read = Script(plan(claim()),*(turn(habit(),queue=(2,)) for _ in interview.CHOICES))
        s = interview.connect([card()],read)
        stage, audit = compare(s,"Store",2)
        self.assertEqual(len(audit["branches"]),4)
        self.assertEqual(len(read.seen),5)
        self.assertEqual([b["next"] for b in audit["branches"]],
                         [habit()["question"],"Stop for now.","Stop for now.",habit()["question"]])
        report=dict(stages=[stage],intro="Demo")
        for output in (render(report),markdown(report)):
            self.assertIn("Stoneware clay",output)
            self.assertNotIn("local-private",output)


    def test_comparison_distinguishes_context_records(self):
        from sol_anchor_replay import compare
        c = claim(relation="context", question="Was this purchase for you?")
        read = Script(plan(c, dict(c, id=2, support=[2])),
                      *(turn(queue=(2,)) for _ in interview.CHOICES))
        s = interview.connect([card(),card(2)],read)
        stage, audit = compare(s,"Shop",2)
        self.assertTrue(all("E2" in b["next"] for b in audit["branches"]))
        self.assertIn("E2",stage["evidence"])
