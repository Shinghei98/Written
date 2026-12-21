import unittest
from copy import deepcopy

from written_ontology.model_v0.feedback import merge_events, replay


def packet(count=3):
    claims = [
        {"id": f"C{i}", "label": f"Interest {i}", "kind": "interest"}
        for i in range(1, count + 1)
    ]
    return {
        "schema": "written-review-v1",
        "claims": claims,
        "queue": [{"id": c["id"]} for c in claims],
    }


def event(event_id, action, exposure=None, *, claim_id="C1", surface="list", **details):
    result = {
        "event_id": event_id,
        "at": "2026-01-01T00:00:00.000Z",
        "action": action,
        "claim_id": claim_id,
        "surface": surface,
    }
    if exposure is not None:
        result["exposure_id"] = exposure
    return result | details


def show(event_id="s", number=1, **overrides):
    return (
        event(
            event_id,
            "shown",
            event_id,
            claim_id=f"C{number}",
            position=number,
            kind="interest",
            label=f"Interest {number}",
        )
        | overrides
    )


class ReviewReplayTests(unittest.TestCase):
    def test_unseen_shown_skip_are_distinct_and_unknown(self):
        states = replay(
            packet(), [show(), show("t", 2), event("r", "skip", "s"), show("u")]
        )
        self.assertEqual(
            [s["review"] for s in states.values()], ["skip", "shown", "unseen"]
        )
        self.assertEqual({s["truth"] for s in states.values()}, {"unknown"})

    def test_no_and_skip_clear_priority_only_for_exact_claim(self):
        original = packet()
        original["claims"][1]["label"] = "Interest 1"
        log = [show(), event("y", "yes", "s"), event("p", "pick", "s"), show("t")]
        for action, truth, priority in [
            ("no", "false", False),
            ("skip", "unknown", False),
            ("yes", "true", True),
        ]:
            states = replay(original, log + [event("a", action, "t")])
            self.assertEqual(states["C1"]["truth"], truth)
            self.assertIs(states["C1"]["priority"], priority)
            self.assertEqual(states["C2"]["truth"], "unknown")

    def test_visibility_is_independent_of_priority_and_truth(self):
        log = [show(), event("y", "yes", "s"), event("p", "pick", "s")]
        before = replay(packet(), log)["C1"]
        log.append(event("h", "hide", "s"))
        self.assertEqual(replay(packet(), log)["C1"], before | {"hidden": True})
        log.append(event("r", "restore", "s"))
        self.assertEqual(replay(packet(), log)["C1"], before)
        log.append(event("u", "unpick", "s"))
        self.assertEqual(replay(packet(), log)["C1"], before | {"priority": False})

    def test_correction_supersedes_without_scoring_original_as_false(self):
        original = packet()
        edit = {"label": "陶芸 🍵", "kind": "experience"}
        log = [
            show(),
            event("y", "yes", "s"),
            event("p", "pick", "s"),
            show("t"),
            event("c", "correct", "t", **edit),
        ]
        state = replay(original, log)["C1"]
        self.assertEqual(
            state,
            edit
            | {
                "claim_id": "C1",
                "origin": "user",
                "review": "correct",
                "version": 1,
                "truth": "true",
                "hidden": False,
                "priority": False,
            },
        )
        self.assertEqual(original, packet())
        for stale in [event("a", "pick", "s"), event("b", "no", "t"), show("w")]:
            with self.subTest(stale=stale), self.assertRaises(ValueError):
                replay(original, log + [stale])
        log += [show("v", **edit), event("q", "pick", "v"), event("z", "yes", "v")]
        self.assertEqual(
            replay(original, log)["C1"], state | {"review": "yes", "priority": True}
        )

    def test_addition_is_an_independent_positive_with_no_model_mapping(self):
        add = event("a", "add", claim_id="U-1", kind="interest", label="Interest 1")
        states = replay(packet(), [add])
        self.assertEqual(states["C1"]["review"], "unseen")
        self.assertEqual(states["U-1"]["review"], "add")
        self.assertEqual(states["U-1"]["origin"], "user")
        self.assertEqual(states["U-1"]["truth"], "true")
        self.assertNotIn("ids", states["U-1"])
        pick = event("p", "pick", "t", claim_id="U-1")
        for bad in [pick, add | {"event_id": "b"}]:
            with self.assertRaises(ValueError):
                replay(packet(), [add, bad])
        self.assertTrue(
            replay(packet(), [add, show("t", claim_id="U-1"), pick])["U-1"]["priority"]
        )

    def test_exposure_binds_claim_wording_surface_and_queue_position(self):
        cards = show(surface="cards")
        yes = event("y", "yes", "s", surface="cards")
        self.assertEqual(replay(packet(), [cards, yes])["C1"]["review"], "yes")
        for log in [
            [yes, cards],
            [cards, yes | {"claim_id": "C2"}],
            [cards, yes | {"surface": "list"}],
            [cards, yes, yes | {"event_id": "n", "action": "no"}],
            [cards, yes | {"action": "hide"}],
            [show(), event("p", "pick", "s")],
            [cards | {"position": 2}],
            [show(label="Changed")],
            [show(kind="experience")],
            [show(claim_id="C4")],
            [show(exposure_id="x")],
        ]:
            with self.subTest(log=log), self.assertRaises(ValueError):
                replay(packet(), log)
        self.assertEqual(
            replay(packet(), [show("s", 3, position=1)])["C3"]["review"], "shown"
        )

    def test_ten_picks_and_release_on_correction(self):
        original = packet(11)
        log = []
        for i in range(1, 12):
            log.extend(
                [
                    show(f"s{i}", i),
                    event(f"y{i}", "yes", f"s{i}", claim_id=f"C{i}"),
                    event(f"p{i}", "pick", f"s{i}", claim_id=f"C{i}"),
                ]
            )
        with self.assertRaises(ValueError):
            replay(original, log)
        log[-1:-1] = [
            show(),
            event("c", "correct", "s", kind="interest", label="New label"),
        ]
        states = replay(original, log)
        self.assertEqual(sum(s["priority"] for s in states.values()), 10)
        self.assertFalse(states["C1"]["priority"])

    def test_strict_event_shape_and_edit_bounds(self):
        for patch in [
            {"at": "2026-02-29T15:23:44Z"},
            {"at": "2026-02-01T01:03:00"},
            {"action": []},
            {"kind": []},
            {"extra": "x"},
            {"position": True},
            {"position": 0},
            {"surface": "other"},
            {"claim_id": " "},
            {"event_id": ""},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                replay(packet(), [show() | patch])
        add = event("a", "add", claim_id="U-1", label="x" * 500, kind="experience")
        replay(packet(), [add])
        for patch in [
            {"label": " "},
            {"label": "x" * 501},
            {"claim_id": "C7"},
            {"exposure_id": None},
        ]:
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                replay(packet(), [add | patch])
        original = packet()
        original["claims"][0]["label"] = "x" * 501
        replay(original, [show(label="x" * 501)])

    def test_append_only_snapshot_retries_and_incremental_batches(self):
        a, b, c = show(), event("y", "yes", "s"), event("p", "pick", "s")
        for batch in [[c], [b, c], [a, a, b, c, c]]:
            self.assertEqual(merge_events([a, b], batch), [a, b, c])
        for batch in [[], [a], [a, b]]:
            self.assertEqual(merge_events([a, b], batch, snapshot=True), [a, b])
        self.assertEqual(merge_events([a, b], [a, b, c], snapshot=True), [a, b, c])
        with self.assertRaises(ValueError):
            merge_events([a, b], [c], snapshot=True)

    def test_divergence_and_reused_ids_fail_without_side_effects(self):
        a, b, c = show(), event("y", "yes", "s"), event("p", "pick", "s")
        existing = [a, b]
        saved = deepcopy(existing)
        for batch in [
            [a, c],
            [b, a],
            [b | {"action": "no"}],
            [c, a],
            [c, c | {"action": "hide"}],
        ]:
            with self.subTest(batch=batch), self.assertRaises(ValueError):
                merge_events(existing, batch)
            self.assertEqual(existing, saved)
        combined = merge_events(existing, [c])
        combined[0]["label"] = "other"
        self.assertEqual(existing, saved)
