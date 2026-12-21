"""Synthetic receipts and opaque image bytes. No model or network access."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from written_ontology import sol_recall as recall


def result(*ids):
    claim = dict(kind="interest", confidence="tentative", label="Ceramics",
                 reason="A recorded pottery workshop.", ids=list(ids))
    return dict(investigation=dict(request="c"*64, response="d"*64), claims=[claim])


def note(observation="Workshop"):
    return dict(model="gpt-6-luna", request="a"*64, response="b"*64, observation=observation)


def photos(count):
    return {f"P{i:04d}": dict(id=f"P{i:04d}", photo=True, source="photos", context="",
                             action="Camera capture", event="outing", date="2025-05-01", ocr_scanned=True)
            for i in range(1, count + 1)}


def detail(key):
    return dict(kind="captured", image=f"images/{key}.jpg", metadata={}, ocr=["Pottery"] if key == "P0026" else [])


class ParticipantRecall(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.vision = self.root / "vision"
        self.text = self.root / "text"
        self.vision.mkdir()
        self.text.mkdir()

    def packet(self, count=0, *, with_text=False):
        cards = photos(count)
        if count:
            (self.vision / "images").mkdir()
        for key, card in cards.items():
            image = self.vision / "images" / (key + ".jpg")
            image.write_bytes(key.encode())
            card["image_sha256"] = recall.sha(image)
        keys = list(cards)
        for start in range(0, count, 25):
            rows = [[k, detail(k)] for k in keys[start:start+25]]
            recall.document(self.vision / f"sheet-{start//25+1:02}.json", rows)
        if with_text:
            cards["T1"] = dict(id="T1", source="netflix", action="Watched",
                               date="2025-05-01", event="view", context="Pottery workshop")
        inputs = {str(f.relative_to(self.root)): recall.sha(f)
                  for f in self.root.rglob("*") if f.is_file()}
        recall.document(self.root / "evidence.json", list(cards.values()))
        recall.document(self.root / "proof.json", dict(schema=recall.INTERNAL_SCHEMA, model=recall.MODEL,
                        review_mode=recall.DIRECT, screening=recall.screening(self.root, cards),
                        image_review=dict(uploaded=count, missing=0, ocr_scanned=count),
                        snapshot="2025-06-01", cards=recall.sha(self.root / "evidence.json"), inputs=inputs))
        return recall.source_index(self.root)

    def test_text_goes_directly_to_global_review_and_cannot_reseal_old_editor(self):
        index = self.packet(with_text=True)
        observed = recall.save_observations(self.root, index, {}, recall.scans(self.root, index))
        self.assertEqual(observed, index)
        self.assertEqual(recall.investigable(observed), index)
        pool, cited = recall.stage_review(self.root, observed, result("T1"))
        self.assertEqual(list(pool.values()), result("T1")["claims"])
        self.assertEqual(cited, index)
        self.assertFalse(list(self.text.glob("*.json")))
        self.assertFalse(list(self.vision.glob("*.json")))
        self.assertFalse((self.root/"rescan").exists())
        self.assertFalse((self.root/"coverage").exists())
        (self.root/"editor").mkdir()
        archive = self.root/"editor/final.json"
        recall.document(archive, dict(summary="You explored ceramics.", summary_ids=["video-001"]))
        with self.assertRaisesRegex(ValueError, "legacy"):
            recall.seal(self.root, self.root/"sealed")
        self.assertEqual(recall.load(archive)["summary_ids"], ["video-001"])
        self.assertFalse((self.root/"sealed").exists())

    def test_unresolved_observation_preserves_independent_ocr_and_place_only(self):
        from written_ontology.observation_rows import rows
        index = photos(4)
        scans = {k:detail(k) for k in index}
        scans["P0001"]["ocr"] = ["North Gallery"]
        scans["P0002"]["metadata"] = {"city":"Westport"}
        scans["P0003"]["ocr"] = ["abc@example.test"]
        scans["P0004"]["metadata"] = {"latitude":123}
        observed = recall.observe(index, {k:note("unresolved") for k in index}, scans)
        kept = recall.investigable(observed)
        self.assertEqual(list(kept), ["P0001","P0002"])
        first, second = rows(kept.values())
        self.assertIsNone(first[4]["observation"])
        self.assertEqual(first[4]["ocr"], ["North Gallery"])
        self.assertEqual(second[4]["metadata"], {"city":"Westport"})

    def test_unresolved_frames_without_other_facts_cannot_support_claims(self):
        index = self.packet(26, with_text=True)
        notes = {k:note("unresolved") for k in index if k.startswith("P")}
        notes["P0026"] = note()
        observed = recall.save_observations(self.root, index, notes, recall.scans(self.root, index))
        self.assertEqual(set(observed), set(index))
        self.assertEqual(set(recall.investigable(observed)), {"P0026", "T1"})
        self.assertEqual(observed["P0026"]["context"], "Workshop")
        self.assertEqual(observed["P0026"]["scan"]["ocr"], ["Pottery"])
        self.assertEqual(observed["T1"], index["T1"])
        self.assertFalse((self.vision/"revisit.json").exists())
        with self.assertRaises(ValueError):
            recall.stage_review(self.root, observed, result("P0001", "T1"))

    def test_observations_require_exact_scope_and_a_complete_receipt(self):
        index = self.packet(1, with_text=True)
        scans = recall.scans(self.root, index)
        rows = {"P0001": note()}
        for bad in ({}, {"T1": note()}, dict(rows, T1=note()), dict(rows, P0002=note()),
                    {"P0001": note(" ")}, {"P0001": dict(note(), request="invalid")},
                    {"P0001": dict(note(), response=None)}, {"P0001": dict(note(), model="")}):
            with self.subTest(notes=bad), self.assertRaises(ValueError):
                recall.observe(index, bad, scans)

    def test_ai_interpretation_preserves_original_and_only_accepts_exact_quotes(self):
        text = "The report suggests ceramics. It could be a gift."
        row = dict(id="T1", source="chatgpt", action="Unverified AI interpretation",
                   date=None, event=None, context=text)
        excerpt = "It could be a gift."
        observed = recall.observe({"T1": row}, {"T1": note(excerpt)}, {})
        self.assertEqual(observed["T1"]["context"], text)
        self.assertEqual(observed["T1"]["observation"], excerpt)
        self.assertEqual(observed["T1"]["action"], row["action"])
        for bad in ({}, {"T1": note("I love ceramics.")}):
            with self.assertRaises(ValueError):
                recall.observe({"T1": row}, bad, {})

    def test_large_inventory_requires_the_final_partial_sheet_and_each_observation(self):
        count = 10001
        cards = photos(count)
        digest = "a" * 64
        inputs = {}
        inputs.update({f"vision/sheet-{i:02d}.json": digest for i in range(1, 402)})
        for key, card in cards.items():
            card["image_sha256"] = digest
            inputs[f"vision/images/{key}.jpg"] = digest
        proof = dict(schema=recall.INTERNAL_SCHEMA, review_mode=recall.DIRECT, inputs=inputs,
                     image_review=dict(uploaded=count, ocr_scanned=count))
        recall._check_inventory(list(cards.values()), proof)
        sheets = ["sheet-101.json", "sheet-99.json", "sheet-100.json"]
        self.assertEqual(sorted(sheets, key=recall.sheet_number), [sheets[1], sheets[2], sheets[0]])
        scans = {k:dict(detail(k), ocr=[]) for k in cards}
        notes = {k:note("unresolved") for k in cards if k != "P10001"}
        with self.assertRaises(ValueError):
            recall.observe(cards, notes, scans)
        notes["P10001"] = note()
        observed = recall.observe(cards, notes, scans)
        self.assertEqual(len(observed), count)
        self.assertEqual(set(recall.investigable(observed)), {"P10001"})
        del inputs["vision/sheet-401.json"]
        with self.assertRaises(ValueError):
            recall._check_inventory(list(cards.values()), proof)

    def test_missing_tail_record_blocks_the_review(self):
        index = self.packet(1501)
        scans = recall.scans(self.root, index)
        notes = {k:note() for k in index if k != "P1501"}
        with self.assertRaises(ValueError):
            recall.observe(index, notes, scans)
        notes["P1501"] = note()
        observed = recall.save_observations(self.root, index, notes, scans)
        self.assertEqual(len(recall.investigable(observed)), 1501)
        pool, cited = recall.stage_review(self.root, observed, result("P1501"))
        self.assertEqual(list(pool.values()), result("P1501")["claims"])
        self.assertEqual(set(cited), {"P1501"})
        self.assertFalse((self.vision/"v4.json").exists())

    def test_wrong_sheet_or_individual_image_metadata_fails(self):
        index = self.packet(26)
        path = self.vision / "sheet-02.json"
        tail = ["P0026", detail("P0026")]
        for rows in ([], [tail, tail], [["P0025", detail("P0025")]],
                     [["P0026", detail("P0001")]], [["P0027", detail("P0027")]]):
            with self.subTest(rows=rows):
                path.unlink()
                recall.document(path, rows)
                with self.assertRaises(ValueError):
                    recall.scans(self.root, index)

    def test_changed_images_unsealed_sheets_and_invalid_inventories_fail(self):
        index = self.packet(1)
        image = self.vision/"images"/"P0001.jpg"
        image.write_bytes(b"altered")
        with self.assertRaisesRegex(ValueError, "Changed packet"):
            recall.source_index(self.root)
        proof = recall.load(self.root / "proof.json")
        del proof["inputs"]["vision/sheet-01.json"]
        with self.assertRaises(ValueError):
            recall._check_inventory(list(index.values()), proof)
        for cards in ([dict(index["P0001"], id="P0002")],
                      [dict(index["P0001"], id="S0001")]):
            with self.assertRaisesRegex(ValueError, "photo inventory"):
                recall._check_inventory(cards, proof)
