"""Synthetic terms for the standalone v1.1 factual graph."""

import json
import sqlite3
import unittest

from written_ontology.v1 import links
from written_ontology.v1.catalogue import LINKS


class TermLinkTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE terms (
                id TEXT PRIMARY KEY, kind TEXT, metadata TEXT, shared INTEGER NOT NULL DEFAULT 1
            );
        """ + links.SCHEMA)
        for name, kind, subtypes in [
            ("artist", "person", []), ("quartet", "group", ["Musical group"]),
            ("song", "work", ["Musical composition"]), ("film", "work", ["Narrative work"]),
            ("album", "work", ["Album"]), ("hero", "character", []),
            ("genre", "concept", ["Genre"]), ("culture", "concept", ["Culture"]),
            ("city", "place", ["City"]), ("festival", "event", ["Festival"]),
            ("flute", "object", ["Musical instrument"]), ("playing", "activity", []),
            ("child", "concept", []), ("left", "concept", []), ("right", "concept", []),
            ("parent", "concept", []), ("root", "concept", []),
        ]:
            roles = {"Instrumentalist": ["Flute"]} if name == "artist" else {}
            self.db.execute("INSERT INTO terms (id, kind, metadata) VALUES (?, ?, ?)",
                            (name, kind, json.dumps(dict(subtypes=subtypes, roles=roles))))
        self.db.commit()

    def test_all_relations_store_once_and_have_independent_direction_keys(self):
        facts = [
            ("genre", "is_a_type_of", "parent", ""),
            ("song", "is_part_of", "album", ""),
            ("artist", "is_a_member_of", "quartet", ""),
            ("song", "credited_to", "artist", "composer"),
            ("film", "performed_by", "artist", ""),
            ("hero", "performed_by", "artist", ""),
            ("song", "appears_in", "film", "original_soundtrack"),
            ("hero", "appears_in", "film", ""),
            ("song", "classified_as", "genre", ""),
            ("film", "about", "quartet", ""),
            ("quartet", "geographic_cultural_link", "city", "origin"),
            ("song", "geographic_cultural_link", "culture", "cultural_association"),
            ("festival", "located_in", "city", ""),
            ("playing", "uses", "flute", ""),
            ("artist", "specializes_in", "flute", "instrumentalist"),
        ]
        self.assertEqual({fact[1] for fact in facts}, set(LINKS))
        for source, relation, target, role in facts:
            for flag in (False, True, True, False):
                links.link(self.db, source, relation, target, role=role, verified=flag)
            forward = links.neighbors(self.db, source)
            reverse = links.neighbors(self.db, target, inverse=True)
            a = next(f for f in forward if f["relation"] == relation and f["target"] == target)
            b = next(f for f in reverse if f["relation"] == relation and f["source"] == source)
            self.assertNotEqual(a.pop("weight_key"), b.pop("weight_key"))
            self.assertEqual(a, b)
        self.assertEqual(self.db.execute("SELECT count(*) FROM term_links").fetchone()[0], len(facts))
        self.db.rollback()
        self.assertFalse(links.neighbors(self.db, "song"))

    def test_recheck_only_the_matching_context(self):
        fact = (self.db, "artist", "is_a_member_of", "quartet")
        links.link(*fact, context="first season")
        self.assertFalse(links.neighbors(self.db, "artist"))
        for period in ("first season", "last season"):
            links.link(*fact, context=period, verified=True)
        links.revoke(*fact, context=" first   season ")
        self.assertEqual([r["context"] for r in links.neighbors(self.db, "artist")], ["last season"])

    def test_diamond_has_unique_ancestors_and_excludes_hidden_paths(self):
        for child, parent in [("child", "left"), ("child", "right"), ("left", "parent"),
                              ("right", "parent"), ("parent", "root")]:
            links.link(self.db, child, "is_a_type_of", parent, verified=True)
        links.link(self.db, "child", "is_part_of", "genre", verified=True)
        self.assertEqual(links.ancestors(self.db, "child"), ["left", "parent", "right", "root"])
        self.db.execute("UPDATE terms SET shared=0 WHERE id='parent'")
        self.assertEqual(links.ancestors(self.db, "child"), ["left", "right"])
        self.assertFalse(links.neighbors(self.db, "root", inverse=True))
        self.assertFalse(links.neighbors(self.db, "parent"))
        links.link(self.db, "root", "is_a_type_of", "child")  # unverified
        with self.assertRaisesRegex(ValueError, "Cyclic"):
            links.link(self.db, "root", "is_a_type_of", "child", verified=True)
        self.db.execute("UPDATE terms SET shared=1 WHERE id='parent'")
        self.assertFalse(links.ancestors(self.db, "root"))
        links.revoke(self.db, "parent", "is_a_type_of", "root")
        self.assertEqual(links.ancestors(self.db, "child"), ["left", "parent", "right"])

    def test_bad_links_fail_before_publication(self):
        for source, relation, target, role in [
            ("child", "is_a_type_of", "child", ""),
            ("child", "is_a_type_of", "unknown", ""),
            ("child", "is_a_type_of", "song", ""),
            ("quartet", "similar_to", "artist", ""),
            ("artist", "specializes_in", "city", "instrumentalist"),
            ("song", "classified_as", "culture", ""),
            ("song", "credited_to", "artist", ""),
            ("artist", "credited_to", "song", "author"),
            ("song", "appears_in", "film", "director"),
            ("film", "appears_in", "album", "original_soundtrack"),
            ("film", "geographic_cultural_link", "genre", "cultural_association"),
            ("flute", "uses", "playing", ""),
        ]:
            with self.subTest(source=source, relation=relation, target=target, role=role):
                with self.assertRaises(ValueError):
                    links.link(self.db, source, relation, target, role=role, verified=True)
        self.assertFalse(self.db.execute("SELECT * FROM term_links").fetchall())
