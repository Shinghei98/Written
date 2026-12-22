"""Local-only fixtures for multiple public names in one global response."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch
from jsonschema import Draft202012Validator

import card_delivery as delivery
import claim_review
import run_sol_analysis as sol
import swipe_receipts as sr
from test_composition_contract import bound, finding, packet
from test_swipe_feedback import OWNER, IMPORT, REV
from written_ontology import public_names
from written_ontology.question_concepts import concept_key, legacy_key, question_id


class PublicNames(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.project = SimpleNamespace(root=self.root,owner=OWNER)
        self.enterContext(patch.object(sol,"_codex",side_effect=AssertionError("offline only")))
        self.pair = dict(english="Han Mira",original="한미라")

    def test_identity_roles_follow_typed_aliases_and_abstain_on_conflicts(self):
        directory = public_names.Catalogue.published(
            [("person", "poet", "Ada North", "詩人", "Ada North", "creator")],
            identities=[
                ("person", "poet", False, ["Ada North"]),
                ("person", "pianist", True, ["Mira Bell", "鈴", "Winter"]),
                ("person", "host", False, ["Winter"]),
                ("group", "authors", False, ["Mira Bell"]),
                ("creator", "ensemble", True, ["Open Fifth"]),
                ("person", "untyped", None, ["River Reed"]),
            ],
        )
        for spelling in ("鈴", "Mira Bell (鈴)", {"english": "Mira Bell", "original": "鈴"}):
            self.assertIs(directory.music_identity("person", spelling), True)
        self.assertIs(directory.music_identity("group", "Open Fifth"), True)
        self.assertIs(directory.music_identity("group", "Mira Bell"), False)
        self.assertIs(directory.music_identity("person", "詩人"), False)
        for spelling in ("Winter", "Winter (詩人)"):
            self.assertEqual(directory.music_identity("person", spelling), "ambiguous")
        self.assertEqual(directory.music_identity("group", "鈴"), "ambiguous")
        for spelling in ("River Reed", "Missing Person"):
            self.assertIsNone(directory.music_identity("person", spelling))

    def panel(self, key, label, subject, form="creator", **options):
        context = f"Poetry reading and discussion: {label}" if form in ("creator","interest_group") else label
        row = dict(id=key,source="x",action="Bookmark",context=context,
                   event=key,date="2026-01-01")
        name = subject.get("english", subject.get("term")) if isinstance(subject, dict) else subject
        original = subject.get("original", "") if isinstance(subject, dict) else ""
        return row, dict(target=form, name=name, original=original,
                         parent="Literature" if form in ("creator","interest_group") else "",
                         enjoyment="targeted" if options.get("follow_up") else "context")

    def run_deck(self,*panels,excluded=()):
        rows = [row for row, _ in panels]
        findings = [finding(spec["target"], spec["name"], n, original=spec["original"], parent=spec["parent"],
                            enjoyment=spec["enjoyment"]) for n, (_, spec) in enumerate(panels, 1)]
        data, _ = packet(rows, *findings, keys=[row["id"] for row in rows], snapshot="2026-01-15")
        return self.seal(data, excluded)

    def seal(self, data, excluded=()):
        raw = sr._json(data).encode()
        self.digest = sha256(raw).hexdigest()
        self.data = data
        out,self.view = delivery.sealed(raw,self.digest,self.root,lambda:None,excluded,owner=OWNER,
                                        directory=getattr(self.project,"name_directory",None))
        for card in out:
            self.wire = sr.bind(card,OWNER,IMPORT,REV,self.digest)
        return out

    def test_only_cited_ocr_can_supply_the_name(self):
        row, spec = self.panel("a", "A poetry reading poster", self.pair)
        row.update(source="photos", action="Screenshot", photo=True,
                   scan=dict(kind="screenshot", metadata={}, ocr=["Poetry reading with 한미라"]))
        card, = self.run_deck((row, spec))
        self.assertEqual(card["question"], "Do you like Han Mira (한미라)?")
        other = dict(row, id="b")
        row = dict(row, scan=dict(row["scan"], ocr=[]))
        data, _ = packet([row, other], finding("creator", "Han Mira", 1, original="한미라", parent="Literature"))
        self.assertFalse(self.seal(data))

    def test_reverse_native_and_english_merge_without_citation_loss(self):
        a = self.panel("a","Han Mira","Han Mira")
        b = self.panel("b","한미라","한미라 (Han Mira)")
        c = self.panel("c","한미라",self.pair)
        for panels in ((a,b,c),(c,b,a)):
            item, = self.run_deck(*panels)
            self.assertEqual(item["question"],"Do you like Han Mira (한미라)?")
            self.assertCountEqual(item["evidence_ids"],["a","b","c"])
            self.assertNotIn("additional_reviews", item["_trace"])
            self.assertEqual(item["_trace"]["request_sha256"], self.data["investigation"]["request"])
            self.assertEqual(item["_trace"]["response_sha256"], self.data["investigation"]["response"])
            self.assertEqual(self.wire["concept_key"],concept_key("Do you like Han Mira?"))
            self.assertEqual(len(self.wire["provenance"]["records"]),3)
        self.assertFalse(self.run_deck(a,b,excluded={"b"}))

    def test_new_reviews_require_separate_fields_for_names(self):
        observed = dict(id="a", source="x", action="Bookmark", context="Han Mira",
                        event="a", date="2026-01-01")
        job, _ = bound([observed])
        check = Draft202012Validator(job.schema["properties"]["findings"]["items"])
        for form in ("creator","interest_group","city","book","game","screen"):
            row = finding(form, "Han Mira", 1, original="한미라",
                          parent="Literature" if form in ("creator","interest_group") else "")
            check.validate(row)
            check.validate(dict(row, name="River", original=""))
            del row["original"]
            self.assertFalse(check.is_valid(row))
        self.assertFalse(self.run_deck(self.panel("a","River",dict(english="River",original=""))))
        single, = self.run_deck(self.panel("a","River",dict(english="River",original="River")))
        self.assertEqual(single["question"],"Do you like River?")

    def test_published_name_resolves_credits_before_pooling_in_final(self):
        self.project.name_directory = public_names.Catalogue.published([
            ("person","p","Han Mira","한미라","Han Mira","creator"),
            ("group","g","Han Mira","花","Han Mira","creator"),
            ("person","wrong","Han Mira","寒","Unrelated","creator")])
        a = self.panel("a","Han Mira","Han Mira")
        b = self.panel("b","한미라","한미라")
        c = self.panel("c","Han Mira",dict(english="Han Mira",original="Han Mira"))
        card, = self.run_deck(a,b,c)
        self.assertEqual(card["question"], "Do you like Han Mira (한미라)?")
        self.assertCountEqual(card["evidence_ids"], ["a","b","c"])
        self.assertEqual(card["structure"]["name"], dict(state="catalogue",concept="p"))
        self.assertFalse(self.run_deck(self.panel("d","Han Mira","Han Mira","book")))

    def test_unresolved_or_ambiguous_public_names_never_default_to_identical(self):
        self.project.name_directory = public_names.Catalogue.published([
            ("person","a","River","River","River","creator"),
            ("person","b","Other Name","Other","Other Name","creator"),
            ("movie","c","Salt","鹽","Salt","work"),
            ("movie","d","Sodium","鹽","Sodium","work"),
            ("movie","e","Dawn","晨","Dawn","work")])
        for name,form in (("River","creator"),("Other Name","creator"),("Salt","screen"),
                          ("鹽","screen"),("Dawn (Live)","screen"),("海 (Live)","screen")):
            self.assertFalse(self.run_deck(self.panel("a",name,name,form)))
        item, = self.run_deck(self.panel("a","Dawn","Dawn","screen"))
        self.assertIn("Dawn (晨)", item["question"])

    def test_only_supported_pairs_can_complete_another_source(self):
        a = self.panel("a","Han Mira","Han Mira")
        b = self.panel("b","Unrelated",self.pair)
        self.assertFalse(self.run_deck(a,b))
        c = self.panel("c","한미라",self.pair)
        d = self.panel("d","Han Mira",dict(english="Han Mira",original="ミラ"))
        self.assertFalse(self.run_deck(a,c,d))

    def test_name_reference_across_actions_does_not_transfer_evidence(self):
        a = self.panel("a","North Sea","North Sea","book")
        b = self.panel("b","北海",dict(english="North Sea", original="北海"),"screen")
        question, = [q for q in self.run_deck(a,b) if q["form"] == "book"]
        self.assertIn("North Sea (北海)",question["question"])
        self.assertEqual(question["evidence_ids"],["a"])
        self.assertEqual(question["structure"]["name"]["response_sha256"], self.data["investigation"]["response"])

    def test_unverified_credit_cannot_be_relabelled_identical_after_binding(self):
        self.run_deck(self.panel("a","River","River"))
        self.data["eligibility"]["a"]["decisions"][0]["subject"] = dict(english="River",original="River")
        with self.assertRaisesRegex(ValueError, "eligibility binding"):
            self.seal(self.data)

    def test_genre_paraphrase_keeps_original_answer_and_never_broadens_roles(self):
        old = "Acoustic guitar repertoire"
        self.assertFalse(self.run_deck(self.panel("a",old,dict(unit="genre",term=old),"genre")))
        # Previously answered descriptions have only their original meaning.
        text = "Do you like acoustic guitar music?"
        key = concept_key(text)
        historical = dict(question=text, concept_key=key, provenance={"policy":{"category":"genre"}})
        db = Mock()
        delivery.remember_public_names(db,OWNER,[historical])
        db.execute.assert_not_called()
        self.assertNotEqual(key,concept_key("Do you enjoy playing acoustic guitar?"))
        self.assertNotEqual(key,concept_key("Do you like guitar music?"))

    def test_translated_title_same_script_and_separate_actions(self):
        title = dict(english="Cloud Harbour",original="Puerto de Nubes")
        read = self.panel("a","Puerto de Nubes",title,"book")
        watched = self.panel("b","Cloud Harbour",title,"screen")
        items = self.run_deck(read,watched)
        self.assertEqual({c["question"] for c in items},
                         {f"Have you ever {v} Cloud Harbour (Puerto de Nubes)?" for v in ("read","watched")})
        self.assertEqual({sr.card_key(c) for c in items},
                         {concept_key(f"Have you ever {v} Cloud Harbour?") for v in ("read","watched")})
        claims,_,_ = claim_review.inventory(self.data,self.digest,(),review=self.view)
        self.assertEqual({c["label"] for c in claims},{"Cloud Harbour (Puerto de Nubes)"})
        self.assertEqual({c["evidence"][0]["context"] for c in claims},
                         {"Cloud Harbour","Puerto de Nubes"})

    def test_mixed_investigations_cannot_form_one_deck(self):
        cards = self.run_deck(self.panel("a","Han Mira",self.pair),
                              self.panel("b","North Sea",dict(english="North Sea", original="北海"),"book"))
        self.assertEqual(len(cards), 2)
        cards[0]["_trace"]["response_sha256"] = sr.digest("another response")
        with self.assertRaises(ValueError):
            delivery.validate(cards)
        self.data["eligibility"]["a"]["request_sha256"] = sr.digest("another request")
        with self.assertRaises(ValueError):
            self.seal(self.data)

    def test_script_orders_qualifiers_and_legacy_receipt(self):
        old = "Do you like 한미라 (Han Mira)?"
        en = "Do you like Han Mira?"
        self.assertEqual(concept_key(old),concept_key(en))
        self.assertEqual(concept_key("Do you like Han Mira（한미라）?"),concept_key(en))
        self.assertNotEqual(question_id(old),question_id(en))
        self.assertNotEqual(legacy_key(old),concept_key(en))
        for qualifier in ("2020","Remake","live","director’s cut"):
            self.assertNotEqual(concept_key("Do you like Cloud Harbour?"),
                                concept_key(f"Do you like Cloud Harbour ({qualifier})?"))
        self.run_deck(self.panel("c","한미라",self.pair))
        proof = self.wire["provenance"]
        raw = {k:v for k,v in proof.items() if k not in ("receipt","public_name")}
        raw.update(question_id=question_id(old),concept_key=legacy_key(old),
                   wording_sha256=sha256(old.encode()).hexdigest())
        sr.verify(dict(raw,receipt=sr.digest(raw)),OWNER,IMPORT,question_id(old),old)
        db = Mock()
        delivery.remember_public_names(db,OWNER,[self.wire])
        db.execute.assert_called_once()
        sql,(mapping,owner) = db.execute.call_args.args
        self.assertEqual(owner,OWNER)
        self.assertNotIn("response_history",sql)
        self.assertEqual(mapping.obj[legacy_key(old)],concept_key(en))
        self.assertEqual(mapping.obj[legacy_key("Do you like 한미라?")],concept_key(en))
        self.assertNotIn(legacy_key("Have you watched 한미라?"),mapping.obj)

    def test_unresolved_homonyms_and_unrelated_names_do_not_create_cards(self):
        self.assertFalse(self.run_deck(self.panel("a","흰바다","흰바다","interest_group")))
        self.assertFalse(self.run_deck(self.panel("b","Instruments",self.pair)))
        a = self.panel("a","Spring",dict(english="Spring",original="春"),"book")
        b = self.panel("b","Spring",dict(english="Spring",original="봄"),"book")
        self.assertFalse(self.run_deck(a,b))

    def test_group_city_and_game_gates_use_final_wording(self):
        for form,english,original in (("interest_group","Winter Wind","冬風"),("city","Blue Harbour","藍港")):
            item, = self.run_deck(self.panel("a",original,dict(english=english,original=original),form))
            self.assertIn(f"{english} ({original})",item["question"])
        play,taste = self.run_deck(self.panel("g","白星",dict(english="White Star",original="白星"),
                                              "game",follow_up=True))
        self.assertEqual(taste["question"],"Do you like White Star (白星)?")
        self.assertEqual(taste["requires_yes"],play["id"])
        self.assertNotEqual(sr.card_key(taste),sr.card_key(play))
