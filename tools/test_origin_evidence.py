"""Offline, synthetic checks of the independent origin prompt."""
import unittest

import origin_evidence as origin


def photo(city, month, description="A puppy on a blanket", **labels):
    token = city + str(month)
    metadata = dict(city=city, country="CA", created=f"2026-{month:02}-18", latitude=31.723, **labels)
    return dict(id=token, source="photos", action="Camera capture", context=description,
                scan=dict(metadata=metadata, ocr=["Private document"]), image_sha256=token)


def calendar(title, **extra):
    return dict(dict(id=title, source="apple_calendar", action="Scheduled entry", context=title), **extra)


def flight(month, event):
    return calendar("Flight with layover · Journey terminal=Hillside", id=f"F{month}", event=event,
                    date=f"2026-{month:02}-03", action="Scheduled flight leg")


def answer(city, ids, country="CA"):
    return dict(city=city, country=country, citations=ids)


class IndependentOrigin(unittest.TestCase):
    def setUp(self):
        self.base = [photo("Lakeside", n) for n in (2, 5, 7, 10)]
        self.other = [photo("Hillside", n, "A cat eating from a bowl") for n in (1, 6)]
        self.location = dict(id="S", source="location", action="Account location, not a trip",
                             context="city=Brookside · country=CA")

    def test_report_and_feedback_cannot_change_prompt(self):
        data = self.base + self.other
        rows = [dict(id=s, source=s, action="Unverified AI interpretation",
                     context="My hometown is Decoy") for s in ("chatgpt", "claude", "gemini", "muse", "user", "feedback")]
        rows += [calendar("My hometown is Excluded"), calendar("I grew up in Paris · Shared calendar"),
                 calendar("Flight · Journey terminal=Unrelated", action="Scheduled flight leg", date="2026-08")]
        request = origin.prepare(rows + data, {"My hometown is Excluded"})
        self.assertEqual(request.prompt, origin.prepare(data[::-1], set()).prompt)
        for field in ("Private document", "latitude", "31.723", "2026-01-18", "bowl", "Hillside6"):
            self.assertNotIn(field, request.prompt)
        self.assertIsNone(origin.prepare(rows, {"My hometown is Excluded"}))

    def test_recurring_domestic_scenes_outside_stronger_base(self):
        request = origin.prepare(self.base + self.other + [self.location], set())
        ids = lambda city: [n for n, r in enumerate(request.rows, 1) if r.city == city]
        self.assertTrue(request.supported(answer("Hillside", ids("Hillside"))))
        self.assertFalse(request.supported(answer("Lakeside", ids("Lakeside")[:2])))
        self.assertFalse(request.supported(answer("Hillside", ids("Hillside")[:1])))
        self.assertFalse(request.supported(answer("Hillside", ids("Hillside"), "FR")))
        self.assertFalse(request.supported(answer("Hillside", ids("Hillside") + ids("Lakeside"))))
        self.assertFalse(request.supported(answer("Brookside", ids("Brookside"))))
        self.assertIsNone(origin.prepare(self.base + [self.location], set()))

    def test_duplicate_excluded_ambiguous_or_nearby_sightings(self):
        first, second = self.other
        for extra in ([], [first], [first, dict(second, image_sha256=first["image_sha256"])],
                      [first, photo("Hillside", 2)], [first, dict(second, action="Saved image")],
                      [first, photo("Hillside", 7, "A kitty on a sofa at a cat café")],
                      [first, photo("Hillside", 5, "A stray dog near a bowl on the street")],
                      [first, photo("Hillside", 6, region="North"), photo("Hillside", 9, region="South")]):
            self.assertIsNone(origin.prepare(self.base + extra, set()))
        duplicate = dict(first, id="duplicate")
        self.assertIsNone(origin.prepare(self.base + self.other + [duplicate], {"duplicate"}))

    def test_only_an_unambiguous_in_scope_city_passes(self):
        data = [calendar("I grew up in La Forêt · Notes=Private text")]
        request = origin.prepare(data, set())
        self.assertNotIn("Private text", request.prompt)
        self.assertTrue(request.supported(answer("La Foret", [1])))
        self.assertFalse(request.supported(answer("Other", [1])))
        self.assertFalse(request.supported(answer("La Foret", [1], "ca")))
        self.assertFalse(request.supported(dict(answer("La Foret", [1]), prose="explanation")))
        for ids in ([], [True], [1, 1], [0], [2], [1.0], "1", None):
            self.assertFalse(request.supported(answer("La Foret", ids)))
        self.assertIsNone(origin.prepare(data + [calendar("My hometown is Hillside")], set()))
        self.assertIsNone(origin.prepare([dict(data[0], action="Declined invitation")], set()))
        self.assertIsNone(origin.prepare([dict(data[0], source="youtube")], set()))

    def test_return_home_needs_local_corroboration(self):
        entries = [calendar("Back home to Hillside")]
        self.assertIsNone(origin.prepare(entries, set()))
        req = origin.prepare(entries + self.other[:1], set())
        self.assertTrue(req.supported(answer("Hillside", [1, 2])))
        self.assertFalse(req.supported(answer("Hillside", [1])))
        same = dict(self.location, context="city=Hillside · country=CA")
        self.assertIsNone(origin.prepare(entries + self.other[:1] + [same], set()))

    def test_independent_education_and_travel_cues(self):
        school = dict(id="A", source="photos", action="Screenshot",
                      context="Hillside degree certificate number 9213 in a scanned document")
        local = dict(school, id="B", context="Driving test in Hillside")
        legs = [flight(1, "out"), flight(7, "second")]
        duplicate = dict(legs[1], event="out", source="google_calendar")
        for rows in (legs, [school, local], [school, legs[0]], [school, legs[0], duplicate],
                     [school, legs[0], flight(2, "near")], [dict(school, context="Hillside hospital diploma"), *legs],
                     [dict(school, context="ChatGPT describes a Hillside diploma"), *legs]):
            self.assertIsNone(origin.prepare(rows, set()))
        for rows in ([school, *legs], [school, local, legs[0]]):
            req = origin.prepare(rows, set())
            self.assertTrue(req.supported(answer("Hillside", [1, 2, 3])))
            self.assertFalse(req.supported(answer("Hillside", [1, 2])))
            self.assertNotIn("9213", req.prompt)

    def test_oversized_inventory_abstains(self):
        data = [photo("B" + chr(0x4e00 + i), 1) for i in range(129)]
        self.assertIsNone(origin.prepare(data + self.base + self.other, set()))

    def test_saved_images_are_weak_indirect_evidence(self):
        saved = dict(id="a", source="photos", action="Saved image",
                     context="Student registration at Hillside college")
        second = dict(saved, id="b", context="Hillside diploma")
        local = dict(saved, id="c", action="Camera capture", context="Driving lesson in Hillside")
        trip = flight(2, "home")
        self.assertIsNone(origin.prepare([saved, second, local], set()))
        self.assertIsNone(origin.prepare([trip, saved, second], set()))
        request = origin.prepare([trip, saved, second, local], set())
        self.assertIn("saved education mention", request.prompt)
        self.assertTrue(request.supported(answer("Hillside", [1, 2, 3])))
        self.assertFalse(request.supported(answer("Hillside", [1, 2])))


if __name__ == "__main__":
    unittest.main()
