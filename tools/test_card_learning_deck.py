"""Synthetic fixtures for offline checks of both question deck formats."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import card_learning_deck as adapter
import concise_profile as cp
import concise_questions as cq
import concept_replay as cr
import role_questions as rq
import topic_taxonomy as tx
from test_concise_questions import claim, choice
from test_role_questions import candidate
from test_topic_taxonomy import evidence
from written_ontology.question_concepts import question_id, concept_key


class Projection(TestCase):
    def test_all_cards_gates_and_incomplete_sources(self):
        claims = [dict(id=f"private-claim-{n}", ids=[f"private-evidence-{n}"],
                       rank=n, category=kind, subject=label)
                  for n, (kind, label) in enumerate(
                      [("genre", "folk"), ("genre", "rock"), ("artist", "Blue Kites")], 1)]
        claims[2]["artist_type"] = "solo"
        choices = {1: choice(1), 2: choice(2), 3: dict(choice(3, genre=2), genre_ranks=[1, 2])}
        deck = dict(claims=claims, questions=cq.assemble(claims, choices, []))
        rows = [dict(sources=["books"]), dict(sources=["photos", "youtube"])]
        for missing in [{}, dict(sources=[]), dict(sources=["books", None]),
                        dict(sources=["photos"], source_count=2)]:
            out = adapter.project(deck, rows + [missing], "demo", "fingerprint")
            self.assertEqual(out["sources"], ["books", "photos", "unknown", "youtube"])
        a, b, artist = out["cards"]
        self.assertEqual(artist["requires_any_yes"], [a["id"], b["id"]])
        self.assertEqual(artist["family"], "artist")
        self.assertEqual(artist["dimensions"], dict.fromkeys(tx.DIMENSIONS, "unknown"))
        self.assertIsNone(artist["events"])
        for private in ("private-", "Blue Kites", "Ask about the choice.", "auto_verify_ids"):
            self.assertNotIn(private, str(out))

    def test_evidence_digest_binds_exact_wording_and_ids(self):
        def card(label="folk", key="first", record="r1"):
            c = dict(id=key, ids=[record], subject=label, category="genre", rank=1)
            deck = dict(claims=[c], questions=cq.assemble([c], {1: choice(1)}, []))
            return adapter.project(deck, [], "demo", "input")["cards"][0]
        first, changed = card(), card("Folk")
        self.assertEqual(first["id"], changed["id"])
        self.assertEqual(first["concept"], changed["concept"])
        self.assertRegex(first["evidence"], "^[0-9a-f]{64}$")
        self.assertEqual(len({c["evidence"] for c in (first, changed, card(key="second"),
                                                      card(record="r2"))}), 4)


class SealedDeck(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.frozen, self.role = root/"ranked", root/"roles"
        self.topic, self.snapshot = self.role/"topics", root/"snapshot"
        self.assertFalse(hasattr(cr, "ask"))
        self.rows = [claim(1, "first image"), claim(2, "second image"),
                     dict(claim(3, "unused"), sources=["youtube"])]
        self.records = [dict(id=r["ids"][0], source=r["sources"][0], event="one outing",
                             action="Saved", date="2025-01-03") for r in self.rows]
        self.enterContext(patch.object(cr, "snapshot", return_value=(self.records, None)))
        self.fingerprint = cp.digest(self.records)
        cr.write(self.frozen/"3-ranked.json", self.rows)
        cr.write(self.frozen/"freeze.json", dict(input=self.fingerprint, ranked=len(self.rows),
                 artifacts={"3-ranked.json": cr.recall.sha(self.frozen/"3-ranked.json")}))

    def build_topic(self):
        meta = tx.tm.metadata(self.rows, self.fingerprint, self.snapshot)
        node = dict(id=1, subject="ecology", family="field", value="high",
                    tier="independent", parents=[], members=[1, 2])
        decisions = [node | evidence(1, [1, 2]) | {
            "status": "ask", "strength": "moderate", "why": "Distinct",
            "counts": tx.tm.summary([1, 2], meta)}]
        self.deck = tx.project(self.rows, decisions)
        design = tx.design_for(self.rows, self.fingerprint, meta)
        cr.write(self.topic/"design.json", design)
        cr.write(self.topic/"decisions.json", decisions)
        cr.write(self.topic/"new.json", self.deck)
        cr.write(self.topic/"freeze.json", dict(design, output=cr.recall.sha(self.topic/"new.json"),
                 artifacts={p.name: cr.recall.sha(p) for p in self.topic.glob("*.json")}))

    def build_role(self):
        self.build_topic()
        dest = self.role
        assessments = [candidate(1, "paddling", [2])]
        roles = rq.rp.project(self.rows, rq.rp.admitted(assessments), [])
        profile = rq.rp.with_topics(roles, self.deck["claims"])
        choices = {1: choice(1), 2: choice(2, follow=True)}
        questions = cq.assemble(profile, choices, self.rows, titles=True)
        seal = cr.recall.load(self.topic/"freeze.json")
        modules = (rq, rq.rp, cp, cq, adapter.delivery, rq.topics, tx, tx.tm)
        design = dict(version=rq.VERSION, profile_version=rq.rp.VERSION, model=rq.MODEL,
                      topic_metadata=seal["metadata"], profile=cp.digest(self.rows), input=self.fingerprint,
                      code={Path(m.__file__).name: cr.recall.sha(Path(m.__file__)) for m in modules})
        for name, data in [
                ("design", design), ("assessments", assessments), ("aliases", []),
                ("profile", profile), ("choices", list(choices.values())),
                ("new", dict(model=rq.MODEL, claims=profile, questions=questions))]:
            cr.write(dest/f"{name}.json", data)
        cr.write(dest/"freeze.json", dict(input=self.fingerprint, claims=cp.digest(self.rows),
                 output=cr.recall.sha(dest/"new.json"), profile=len(profile),
                 questions=len(questions), opening=len(rq.review_state(questions, {})["questions"]),
                 artifacts={p.name: cr.recall.sha(p) for p in dest.glob("*.json")}))

    def test_topic_includes_unused_sources_and_one_known_outing(self):
        self.build_topic()
        result = adapter.read_deck(self.frozen, self.topic, self.snapshot)
        self.assertEqual(result["version"], tx.VERSION)
        self.assertEqual(result["fingerprint"], self.fingerprint)
        self.assertEqual(result["sources"], ["photos", "youtube"])
        card, = result["cards"]
        text = "Are you interested in ecology?"
        self.assertEqual(card["id"], question_id(text))
        self.assertEqual(card["concept"], concept_key(text))
        self.assertEqual(card["events"], 1)
        self.assertEqual(card["family"], "field")
        self.assertEqual(card["dimensions"], evidence(1, [1, 2])["dimensions"])
        with self.assertRaises(ValueError):
            adapter.read_deck(self.frozen, self.topic)
        self.records[0]["source"] = "other"
        with self.assertRaises(ValueError):
            adapter.read_deck(self.frozen, self.topic, self.snapshot)

    def test_unobserved_events_do_not_use_per_claim_counts(self):
        self.snapshot = None
        with patch.object(cr, "snapshot", side_effect=AssertionError):
            self.build_topic()
            card, = adapter.read_deck(self.frozen, self.topic)["cards"]
        self.assertEqual(card["events"], 0)

    def test_uncited_snapshot_source_is_retained(self):
        self.records.append(dict(id="unused", source="spotify"))
        self.fingerprint = cp.digest(self.records)
        seal = cr.recall.load(self.frozen/"freeze.json")
        cr.write(self.frozen/"freeze.json",dict(seal,input=self.fingerprint))
        self.build_topic()
        result = adapter.read_deck(self.frozen, self.topic, self.snapshot)
        self.assertIn("spotify", result["sources"])

    def test_role_activity_and_preference_remain_distinct(self):
        self.build_role()
        result = adapter.read_deck(self.frozen, self.role, self.snapshot)
        self.assertEqual(result["version"], rq.VERSION)
        topic, activity, follow_up = result["cards"]
        self.assertEqual(topic["events"], 1)
        self.assertEqual(activity["intent"], "activity_experience")
        self.assertEqual(follow_up["intent"], "activity_preference")
        self.assertEqual(follow_up["requires_yes"], activity["id"])
        self.assertNotEqual(follow_up["concept"], activity["concept"])
        self.assertNotIn("paddling", str(result))
        for path in (self.frozen/"3-ranked.json", self.topic/"decisions.json",
                     self.role/"assessments.json", self.role/"choices.json", self.role/"new.json"):
            with self.subTest(file=path.name):
                before = path.read_bytes()
                path.write_bytes(before + b" ")
                with self.assertRaises(ValueError):
                    adapter.read_deck(self.frozen, self.role, self.snapshot)
                path.write_bytes(before)

    def test_role_rejects_even_rehashed_mismatches(self):
        self.build_role()
        path = self.role/"new.json"
        original, seal = cr.recall.load(path), cr.recall.load(self.role/"freeze.json")
        for field, value in (("question", "Have you ever tried Paddling?"),
                             ("claim_ids", [original["claims"][0]["id"]]),
                             ("evidence_ids", ["e1"])):
            with self.subTest(field=field):
                changed = list(original["questions"])
                changed[1] = dict(changed[1], **{field: value})
                cr.write(path, dict(original, questions=changed))
                seal["output"] = seal["artifacts"]["new.json"] = cr.recall.sha(path)
                cr.write(self.role/"freeze.json", seal)
                with self.assertRaisesRegex(ValueError, "choices and evidence"):
                    adapter.read_deck(self.frozen, self.role, self.snapshot)
