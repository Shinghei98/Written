"""Synthetic private pet archives in the exact order-capture format. No network."""
import base64
import csv
import gzip
from hashlib import sha256
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import Mock

from pet_reference import select_reference

RUN = "00000000-0000-401B-A33B-000000000001"
HEADER = ("record_type,order_id,product_id,product_title,order_date,quantity,pet_id,pet_name,"
          "species,breed,birthday,age,sex,weight,weight_unit,gotcha_day,color,mixed_breed,"
          "spayed_or_neutered").split(",")


def encode(obj):
    return gzip.compress(json.dumps(obj).encode())


def capture(source, pets, columns=19, *, failures=0, run=RUN):
    """Toy portraits can be opaque bytes because actual decoding belongs to the artist."""
    src = source + "_orders"
    prefix = f"{src}__{run}__"
    name = prefix + "manifest.json.gz"
    files = {}
    profiles = []
    stream = StringIO()
    writer = csv.writer(stream)
    writer.writerow(HEADER[:columns])
    writer.writerow(["purchase", "order1", "P1", "Cat food,\nseasonal", "", "3"] + [""]*(columns - 6))

    def append(kind, data):
        start = len(files) + 1
        split = max(1, len(data) // 2)
        for offset, part in ((0, data[:split]), (split, data[split:])):
            number = len(files) + 1
            files[prefix + f"page-{number}.json.gz"] = encode(dict(
                kind=kind, source=src, capture_run_id=run, page_number=number, offset=offset,
                body_bytes=len(part), body_sha256=sha256(part).hexdigest(),
                body_base64=base64.b64encode(part).decode()))
        return dict(bytes=len(data), sha256=sha256(data).hexdigest(), first_page=start, page_count=2)

    for item, pet, species, breed, color, picture in pets:
        writer.writerow((["pet_profile"] + [""]*5 + [item, pet, species, breed, "2001", "", "M",
                          "27", "kg", "", color, "false", "false"])[:columns])
        detail = " · ".join(filter(None, (species, breed)))
        profiles.append(dict(source=source, item_id=item or f"{pet}|{species}", name=pet,
                             creator=species, detail=detail, color=color or None, manifest=name))
    original = append("activity_csv_part", stream.getvalue().encode())
    portraits = []
    for item, pet, species, breed, color, picture in pets:
        if picture:
            rid = ["pet", item] if item else ["pet", "", pet.lower(), species.lower()]
            portraits.append(dict(pet_record_id=rid, pet_name=pet, content_type="image/png",
                                  **append("pet_portrait_part", picture)))
    manifest = dict(schema="written-activity-csv-v1", capture_status="complete",
                    capture_run_id=run, source=src, page_count=original.pop("page_count"),
                    history_coverage="account_history", provenance=f"written_csv_from_{source}_account_pages",
                    original_file=dict(content_type="text/csv", bytes=original["bytes"], sha256=original["sha256"]))
    if columns == 19:
        manifest.update(pet_portraits=portraits, pet_portrait_failures=failures)
    files[name] = encode(manifest)
    return profiles, files


class References(TestCase):
    dog = ("9", "Ollie", "Dog", "Husky", "Black and white", b"one")
    cat = ("", "Lúa", "Cat", "Siamese, Shorthair", "Gray", b"two")
    other = ("8", "Taffy", "Rabbit", "Lionhead", "Brown", None)

    def test_priority_and_minimum_disclosure(self):
        profiles, files = capture("chewy", [self.other, self.dog, self.cat])
        read = Mock(side_effect=files.__getitem__)
        self.assertEqual(select_reference([profiles[0], profiles[2], profiles[1]], read),
                         ("Cat · Siamese, Shorthair · Gray", b"two"))
        # The other pet's image pages are never read, and a capture is fetched only once.
        self.assertEqual([c.args[0].split("__")[-1] for c in read.call_args_list],
                         ["manifest.json.gz", "page-1.json.gz", "page-2.json.gz",
                          "page-5.json.gz", "page-6.json.gz"])
        self.assertEqual(select_reference(profiles, files.__getitem__),
                         ("Dog · Husky · Black and white", b"one"))

    def test_cross_store_and_reused_item_id(self):
        a, first = capture("chewy", [self.other])
        b, second = capture("petsmart", [("8", *self.dog[1:])])
        self.assertEqual(select_reference(a + b, (first | second).__getitem__),
                         ("Dog · Husky · Black and white", b"one"))
        self.assertIsNone(select_reference([dict(a[0], **{k: b[0][k] for k in ("name", "creator", "detail")})],
                                           first.__getitem__))

    def test_description_without_photo_including_legacy_imports(self):
        for source, columns in (("chewy", 15), ("petsmart", 16), ("petsmart", 19)):
            profiles, files = capture(source, [(*self.other[:4], "", None)], columns)
            self.assertEqual(select_reference(profiles, files.__getitem__), ("Rabbit · Lionhead", None))
        self.assertEqual(select_reference([dict(profiles[0], manifest=None, color="Café")], self.fail),
                         ("Rabbit · Lionhead · Café", None))

    def test_failed_attachment_requires_recapture_and_preserves_other_references(self):
        missing = ("", "Pip", "Bird", "Cockatiel", "Pied", None)
        rows, files = capture("chewy", [missing, self.dog], failures=1)
        self.assertIsNone(select_reference(rows[:1], files.__getitem__))
        self.assertEqual(select_reference(rows, files.__getitem__),
                         ("Dog · Husky · Black and white", b"one"))
        other, second = capture("petsmart", [self.other])
        self.assertEqual(select_reference(rows[:1] + other, (files | second).__getitem__),
                         ("Rabbit · Lionhead · Brown", None))
        # Only a new capture can restore this store's eligibility. No reuse
        # of the failed capture, even when the pet's identity stays the same.
        for picture in (None, b"bird"):
            fresh, new_files = capture("chewy", [(*missing[:-1], picture)], run=RUN[:-1] + "2")
            self.assertEqual(select_reference(fresh, (files | new_files).__getitem__),
                             ("Bird · Cockatiel · Pied", picture))

    def test_same_portrait_on_distinct_profiles_does_not_establish_likeness(self):
        shared = ("20", "Moss", "Dog", "Husky", "Brown", self.dog[-1])
        rows, files = capture("petsmart", [self.dog, shared, self.cat])
        read = Mock(side_effect=files.__getitem__)
        self.assertIsNone(select_reference(rows[:2], read))
        self.assertEqual(read.call_count, 3)  # manifest and CSV only
        self.assertEqual(select_reference(rows, files.__getitem__),
                         ("Cat · Siamese, Shorthair · Gray", b"two"))

    def test_future_profiles_reusing_an_id_are_read_from_the_current_archive(self):
        for kind, breed, color, photo in [
            ("Reptile", "Bearded Dragon", "Sand", b"lizard"),
            ("Fish", "Betta", "Blue", None),
            ("Cat", "Maine Coon", "Smoke", b"kitten"),
        ]:
            rows, files = capture("chewy", [("9", "Dune", kind, breed, color, photo)])
            self.assertEqual(select_reference(rows, files.__getitem__),
                             (f"{kind} · {breed} · {color}", photo))

    def test_swift_color_projection_and_normalized_pet_name(self):
        rows, files = capture("petsmart", [("9", "Ｓａｇｅ", "Dog", "Collie", "Blonde;White", b"dog")])
        self.assertEqual(select_reference([dict(rows[0], color="Blonde White")], files.__getitem__),
                         ("Dog · Collie · Blonde White", b"dog"))
        rows, files = capture("chewy", [("9", "Ｓａｇｅ", "Dog", "Collie", "Sage", None)])
        self.assertEqual(select_reference(rows, files.__getitem__), ("Dog · Collie", None))

    def test_unsupported_sources_products_and_unusable_appearance(self):
        row = dict(source="chewy", name="Taffy", creator="Cat", item_id="8", detail="Cat", color="")
        for params in ({}, dict(item_id=""), dict(color="unknown"), dict(color="Taffy"), dict(color="Not added yet"),
                       dict(detail="Cat · https://example.org"), dict(creator="", detail="", color="Red"),
                       dict(color="123-456"), dict(detail="Cat · " + "a"*81), dict(color="person@example.com"),
                       dict(source="amazon", color="Green"), dict(data_type="purchased_product", color="Red")):
            self.assertIsNone(select_reference([dict(row, **params)], self.fail))
        self.assertEqual(select_reference([dict(row, color="Tabby")], self.fail), ("Cat · Tabby", None))
        profiles, files = capture("petsmart", [("98", "Kim", "", "", "", b"photo")])
        self.assertEqual(select_reference(profiles, files.__getitem__), ("", b"photo"))

    def test_no_stale_or_partially_verified_profiles(self):
        rows, files = capture("chewy", [self.dog])
        for field in ("name", "item_id", "creator", "detail", "color"):
            self.assertIsNone(select_reference([dict(rows[0], **{field: "other"})], files.__getitem__))
        key = rows[0]["manifest"]
        meta = json.loads(gzip.decompress(files[key]))
        for status in ("profiles_unverified", "profilesUnverified", "interrupted", None, "unknown"):
            files[key] = encode(dict(meta, history_coverage=status))
            self.assertIsNone(select_reference(rows, files.__getitem__))

    def test_invalid_object_names_never_read(self):
        rows, _ = capture("petsmart", [self.cat])
        name = rows[0]["manifest"]
        for bad in (name.lower(), name.replace("petsmart", "chewy"), "../" + name, name + "/extra", ""):
            with self.assertRaises(ValueError):
                select_reference([dict(rows[0], manifest=bad)], self.fail)

    def test_corrupt_manifest_rejected_before_portrait_access(self):
        profiles, files = capture("chewy", [self.dog])
        key = profiles[0]["manifest"]
        manifest = json.loads(gzip.decompress(files[key]))
        for bad in (dict(source="petsmart_orders"), dict(capture_run_id="wrong"),
                    dict(provenance=None), dict(provenance="written_csv_from_petsmart_account_pages"),
                    dict(capture_status="truncated"), dict(page_count=True), dict(page_count=99999),
                    dict(pet_portraits=None), dict(original_file={}), dict(schema="unsupported"),
                    dict(pet_portrait_failures=True), dict(pet_portrait_failures=-1),
                    dict(pet_portrait_failures=1)):
            files[key] = encode(dict(manifest, **bad))
            with self.assertRaisesRegex(ValueError, "pet-archive-invalid"):
                select_reference(profiles, files.__getitem__)
        for bad in (dict(pet_name="Wrong"), dict(pet_record_id=["pet", "100"]),
                    dict(bytes=9*1024*1024), dict(content_type="image/svg+xml"),
                    dict(page_count=0), dict(first_page=1), dict(sha256="corrupted")):
            entry = dict(manifest["pet_portraits"][0], **bad)
            files[key] = encode(dict(manifest, pet_portraits=[entry]))
            with self.assertRaisesRegex(ValueError, "pet-archive-invalid"):
                select_reference(profiles, files.__getitem__)

    def test_page_corruption_and_transient_failures_never_downgrade(self):
        profiles, files = capture("chewy", [self.other, self.dog])
        for key in list(files)[:4]:
            obj = json.loads(gzip.decompress(files[key]))
            for bad in (dict(body_bytes=0), dict(body_sha256="wrong"), dict(body_base64="!"),
                        dict(offset=-1), dict(source="wrong"), dict(kind="wrong"), dict(page_number=True)):
                with self.assertRaisesRegex(ValueError, "pet-archive-invalid"):
                    select_reference(profiles, (files | {key: encode(dict(obj, **bad))}).__getitem__)
        files.pop(key)
        with self.assertRaises(KeyError):
            select_reference(profiles, files.__getitem__)

    def test_duplicate_or_unbounded_archive(self):
        profiles, files = capture("petsmart", [self.dog, self.dog])
        with self.assertRaises(ValueError):
            select_reference(profiles, files.__getitem__)
        for bad in (b"plain", encode([]), gzip.compress(b" " * (2*1024*1024+1)), encode({}) * 2):
            with self.assertRaisesRegex(ValueError, "pet-archive-invalid"):
                select_reference(profiles, lambda _: bad)
