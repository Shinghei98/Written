import json
from pathlib import Path
import re
import unittest

from written_ontology.v1 import catalogue as c


class CatalogueTests(unittest.TestCase):
    def test_handbook_alignment(self):
        handbook = (Path(__file__).resolve().parents[2] / "docs" / "WRITTEN-ONTOLOGY.md").read_text(
            encoding="utf-8"
        )
        self.assertTrue(handbook.startswith(f"# Written Ontology · v{c.VERSION}\n"))
        rows = re.findall(r"^\| ([A-Za-z]+) \| (.+) \|$", handbook, re.MULTILINE)
        types = [name.lower() for name, definition in rows if name != "Type" and definition.strip()]
        self.assertCountEqual(c.TYPES, types)

    def test_registry_vocabulary(self):
        # The registry owns the detailed vocabulary independently of the term guide.
        registry = c.registry()
        self.assertEqual(len(set(registry["domains"])), 28)
        self.assertEqual(len(registry["roles"]), 74)
        self.assertEqual(len(set(registry["links"])), 12)
        self.assertEqual(tuple(registry["relationships"]),
                         ("interest", "dislike", "familiarity", "intention", "experience"))
        c.validate_term("person", registry["domains"], [], dict.fromkeys(registry["roles"], ()))

    def test_registry_scope_and_isolation(self):
        export = c.registry()
        self.assertEqual(export, json.loads(json.dumps(export)))
        self.assertEqual(set(export["actions"]), {"work", "activity", "place", "event"})
        self.assertEqual(set(export["actions"]["place"]), {"visited", "lived_in"})
        self.assertEqual(set(export["actions"]["event"]), {"attended", "participated"})
        self.assertEqual(export["actions"]["activity"], ["tried"])
        self.assertEqual(set(export["actions"]["work"]), {"watched", "played", "read", "listened_to"})
        for key, info in export["relationships"].items():
            self.assertEqual(info["internal"], key in {"familiarity", "intention"})
            expected = c.ACTIONS if key == "experience" else c.TYPES
            self.assertEqual(set(info["types"]), set(expected))
        self.assertEqual(export["private_exceptions"]["pet_ownership"],
                         {"type": "object", "subtype": "Animal"})
        self.assertNotIn("pet_ownership", export["relationships"])
        export["actions"]["work"].clear()
        export["roles"]["Instrumentalist"] = "False specialization"
        self.assertTrue(c.registry()["actions"]["work"])
        self.assertEqual(c.registry()["roles"]["Instrumentalist"], "Instrument")

    def test_multiple_roles_and_unresolved_facets(self):
        c.validate_term("person", ("Music", "Visual arts"), (), {
            "Instrumentalist": ("Cello", "胡琴"), "Visual artist": ("Ink",), "Model": (),
        })
        c.validate_term("person", [], [], {"Game developer": ["Mobile", "console"]})
        c.validate_term("concept", ["Design & architecture"], [], {})
        c.validate_term("concept", [], ["Style", "Genre"], {})
        c.validate_term("organization", [], ["Brand", "Company"], {})
        c.validate_term("object", [], [], {})
        c.validate_term("character", ["Games"], [], {})
        c.validate_term("event", ["Sports"], ["Competition"], {})

    def test_reject_incompatible_terms(self):
        for args in (
            ("franchise", [], [], {}),
            ("person", [], ["Singer"], {}),
            ("character", [], ["Hero"], {}),
            ("object", [], ["Food", "Asset"], {}),
            ("work", [], ["Company"], {}),
            ("group", [], [], {"Singer": []}),
            ("person", [], [], {"Model": ["Runway"]}),
            ("person", [], [], {"Game director": ["RPG"]}),
            ("person", [], [], {"Game designer": ["PC"]}),
            ("person", [], [], {"Athlete": ["Sport", "sport"]}),
            ("person", [], [], {"Photographer": []}),
            ("activity", ["Undefined"], [], {}),
            ("activity", ["Music", "Music"], [], {}),
            ([], [], [], {}),
            ("concept", "Music", [], {}),
            ("concept", [], "Genre", {}),
            ("concept", [], [], []),
            ("person", [], [], {"Singer": "Jazz"}),
            ("person", [], [], {"Athlete": [{"sport": "Polo"}]}),
            ("person", [], [], {"Athlete": [" "]}),
        ):
            with self.subTest(args=args), self.assertRaises(ValueError):
                c.validate_term(*args)
