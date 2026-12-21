"""Synthetic verification of the handoff from checked candidates to the v1.1 store."""

from copy import deepcopy
import json
import unittest

from written_ontology.v1 import Packet, Proposition, Store, catalogue, extraction as x


def tag(n=1, **fields):
    return dict(dict(id=n, term="紙漉き", type="activity", domain="Crafts & collecting",
                     parent="", relationship="experience", action="tried", basis="inferred"), **fields)


def observation(i, source="classes"):
    return dict(id=i, source=source, action="saved", date=None, event="same-occasion",
                context="A small workshop listing", synthetic=True, owner="private-a")


def claim(ids, **kw):
    return dict(dict(label="Papermaking workshop", kind="experience", ids=ids,
                     confidence="tentative", reason="One possible workshop visit."), **kw)


class Extraction(unittest.TestCase):
    def setUp(self):
        self.store = self.enterContext(Store(synthetic=True))
        self.cards = [observation("local-b"), observation("local-a", "photos")]
        self.pool = {"reader-5": claim(["local-b"]), "reader-1": claim(["local-a"])}
        self.trail = {k: {"target": k} for k in self.pool}
        self.allowed = {"classes", "photos"}
        self.packet = Packet("private-a", "synthetic-reader", self.cards,
                             allowed_sources=self.allowed, synthetic=True)

    def panel(self, hints, checked=None):
        return x.panel(self.cards, self.pool, self.pool if checked is None else checked,
                       self.trail, hints, model=self.packet.model)

    def test_guidance_contains_no_catalogue_or_owner_and_preserves_base(self):
        base = dict(type="object", properties={"keep": {"type": "array"}},
                    required=["keep"], additionalProperties=False)
        saved = deepcopy(base)
        result = x.extend(base)
        self.assertEqual(base, saved)
        self.assertIn("annotations", result["properties"])
        self.assertIn("annotations", result["required"])
        self.assertNotIn("紙漉き", x.GUIDANCE)
        self.assertNotIn("private-a", x.GUIDANCE)
        self.assertIn(x.FORMAT, x.GUIDANCE)
        for domain in catalogue.DOMAINS:
            self.assertNotIn(domain.casefold(), x.GUIDANCE.casefold())
        item = result["properties"]["annotations"]["items"]
        self.assertEqual(set(item["required"]), set(tag()))
        self.assertNotIn("enum", item["properties"]["term"])
        self.assertNotIn("ids", item["properties"])
        self.assertNotIn("confidence", item["properties"])

    def test_unseen_singleton_and_unknown_category_survive_without_writes(self):
        a = tag(2, type="unclassified", domain="Fluid sound", term="Hydrophonic sound walks")
        p = self.panel([a, tag(parent="Hand crafts")])
        out = x.resolve(self.store, self.packet, p)
        self.assertEqual(out["reader-5"]["resolution"], "novel")
        self.assertEqual(out["reader-5"]["claim"]["confidence"], "tentative")
        self.assertEqual(out["reader-5"]["annotation"]["parent"], "Hand crafts")
        self.assertEqual(out["reader-1"]["resolution"], "open")
        self.assertEqual(out["reader-1"]["annotation"]["term"], a["term"])
        self.assertEqual(out["reader-1"]["claim"]["ids"], ["local-a"])
        self.assertIsNone(out["reader-1"]["domain"])
        self.assertEqual(self.store.candidates("紙漉き"), [])
        self.assertEqual(self.store.review("private-a"), [])

    def test_no_vocabulary_gate_or_implied_confirmation(self):
        self.store.register("t", "activity", "Papermaking", aliases=["紙漉き"])
        p = self.panel([tag()])
        resolved = x.resolve(self.store, self.packet, p)
        self.assertEqual(resolved["reader-5"]["candidates"], ["t"])
        self.assertEqual(resolved["reader-1"]["status"], "missing")
        self.assertFalse(self.store.review("private-a"))
        r = x.record_checked(self.store, self.packet, p, "reader-5",
                             Proposition("t", "experience", "tried"), basis="inferred")
        saved = self.store.inspect("private-a", r)
        self.assertEqual(saved["policy"], x.POLICY)
        self.assertEqual(x.bundle([p], self.pool, {})["format"], x.FORMAT)
        self.assertEqual(saved["ids"], ["local-b"])
        self.assertEqual(saved["discovery"], "independent")
        self.assertEqual(saved["confidence"], "tentative")
        self.assertFalse(list(self.store.examples("private-a")))
        self.assertFalse(self.store.review("private-a")[0]["ask"])

    def test_collisions_type_conflicts_and_guessing_do_not_bind(self):
        self.store.register("a", "work", "紙漉き")
        p = self.panel([tag()])
        self.assertEqual(x.resolve(self.store, self.packet, p)["reader-5"]["resolution"], "type_conflict")
        self.store.register("b", "activity", "紙漉き")
        self.assertEqual(x.resolve(self.store, self.packet, p)["reader-5"]["resolution"], "collision")
        with self.assertRaises(ValueError):
            x.record_checked(self.store, self.packet, p, "reader-5",
                             Proposition("b", "experience", "tried"), basis="observed")
        self.assertFalse(self.store.review("private-a"))

    def test_invalid_tags_never_add_evidence_or_destroy_claims(self):
        for hints, expected in [
            (None, "missing"), ([tag(0), tag(True), tag(3)], "missing"),
            ([tag(), tag()], "ambiguous"), ([tag(ids=["local-a"])], "malformed"),
            ([tag(term="")], "open"), ([tag(type="object")], "incompatible"),
            ([tag(relationship="interest", action="")], "review_relationship"),
        ]:
            with self.subTest(expected=expected):
                p = self.panel(hints)
                item = p["items"]["reader-5"]
                self.assertEqual(item["status"], expected)
                self.assertEqual(item["claim"], self.pool["reader-5"])
                self.assertEqual(len(p["items"]), 2)

    def test_disputed_merge_keeps_both_actions_private(self):
        self.trail["reader-1"]["target"] = "reader-5"
        tags = [tag(i, term="Story", type="work", action=a)
                for i, a in enumerate(("read", "watched"), 1)]
        out = x.resolve(self.store, self.packet, self.panel(tags))
        self.assertEqual([item["resolution"] for item in out.values()], ["merge_conflict"] * 2)
        self.assertEqual([item["annotation"]["action"] for item in out.values()], ["read", "watched"])
        self.assertFalse(self.store.review("private-a"))

    def test_new_relationship_hints_need_review(self):
        self.pool["reader-5"]["kind"] = "pattern"
        for rel in ("dislike", "intention", "familiarity", "interest"):
            out = self.panel([tag(relationship=rel, action="")])["items"]["reader-5"]
            self.assertEqual(out["status"], "review_relationship")
            self.assertEqual(out["annotation"]["relationship"], rel)
        self.assertFalse(self.store.review("private-a"))

    def test_action_survives_same_identity_and_source(self):
        self.store.register("w", "work", "Story")
        self.pool["reader-1"]["ids"] = ["local-b"]
        tags = [tag(i, term="Story", type="work", action=action)
                for i, action in enumerate(("read", "watched"), 1)]
        p = self.panel(tags)
        for key, t in zip(self.pool, tags):
            x.record_checked(self.store, self.packet, p, key,
                             Proposition("w", "experience", t["action"]), basis="inferred")
        self.assertEqual([x["claim"]["action"] for x in self.store.review("private-a")],
                         ["read", "watched"])

    def test_rewrites_drops_and_merges_cannot_move_citations(self):
        self.pool["reader-5"]["ids"].append("local-a")
        narrow = claim(["local-b"])
        self.trail["reader-1"]["target"] = None
        p = self.panel([tag(), tag(2)], {"reader-5": narrow})
        self.assertEqual(p["items"]["reader-5"]["claim"]["ids"], ["local-b"])
        self.assertEqual(p["items"]["reader-1"], {"target": None, "status": "rejected"})
        self.assertEqual(p["ignored"], 1)
        self.trail["reader-1"]["target"] = "reader-5"
        merged = self.panel([tag(), tag(2)])
        self.assertEqual(merged["items"]["reader-1"]["claim"]["ids"], ["local-a"])
        for bad in (claim(["local-b"]), claim(["outside"]), claim(["local-a"], confidence="supported")):
            with self.assertRaises(ValueError):
                self.panel([tag()], dict(self.pool, **{"reader-1": bad}))

    def test_packet_binding_and_coverage(self):
        p = self.panel([tag(), tag(2)])
        with self.assertRaises(ValueError):
            x.bundle([p, p], self.pool, {})
        with self.assertRaises(ValueError):
            x.bundle([], self.pool, {})
        self.assertEqual(x.bundle([], [], {})["counts"], {})
        counts = x.bundle([p], [*self.pool, "copy"], {"copy": "same"})
        self.assertEqual(counts["duplicates"], ["copy"])
        snapshot = dict(x.bundle([p], self.pool, {}), proof_sha256="proof")
        args = dict(proof_sha256="proof", model=self.packet.model, candidates=self.pool,
                    verified=self.pool, trail=self.trail, permitted_rows={c["id"]: c for c in self.cards},
                    allowed_sources=self.allowed)
        saved = json.loads(json.dumps(snapshot, sort_keys=True))
        self.assertEqual(len(x.resolve_bundle(self.store, "private-a", saved, **args)), 2)
        for change in [dict(proof_sha256="wrong"), dict(model="other"), dict(allowed_sources={"classes"})]:
            with self.assertRaises(ValueError):
                x.resolve_bundle(self.store, "private-a", saved, **dict(args, **change))
        with self.assertRaises(ValueError):
            x.resolve_bundle(self.store, "private-b", saved, **args)
        self.cards[1]["context"] = "Changed input, even outside the first claim"
        with self.assertRaises(ValueError):
            x.resolve_bundle(self.store, "private-a", saved, **args)
        saved["panels"][0]["items"]["reader-5"]["claim"]["ids"] = ["local-a"]
        with self.assertRaises(ValueError):
            x.resolve_bundle(self.store, "private-a", saved, **args)
