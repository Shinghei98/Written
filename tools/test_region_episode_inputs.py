"""Source preparation of occurrence identifiers. All inputs are synthetic."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID

from PIL import Image

import prepare_internal_recall as prep
from written_ontology.sol_standalone import prepare_account


class EpisodeInputTests(unittest.TestCase):
    key = b"for independent synthetic orders"

    def test_order_lines_are_grouped_only_by_the_order_reference(self):
        number, other = "123-1234567-1234567", "123-7654321-7654321"
        owner = UUID("00000000-0000-4000-8000-000000000002")
        def line(name, item, **extra):
            return dict(source="amazon", user_id=str(owner), item_id=item, name=name,
                        data_type="purchased_product", extra=extra)
        rows = [line("A", number+"|B012345678", asin="B012345678"),
                line("B", number+"|B", order=number),
                line("C", other+"|B012345678", asin="B012345678"),
                line("D", "B012345678|February 3, 2025"),
                line("E", number+"|B012345678", order=other),
                line("F", str(other)+"|February 3, 2025")]
        now = "2025-03-01T00:00:00Z"
        snapshot = dict(records=rows, connections=["amazon"], at=now)
        connected, _ = prep._records(snapshot, owner, {"amazon"}, self.key, now, True, internal=True)
        standalone, *_ = prepare_account(snapshot, self.key, internal=True)
        for records in (connected, standalone):
            a,b,c,d,e,f = [r["event"] for r in records]
            self.assertTrue(a and c)
            self.assertEqual(a,b)
            self.assertNotEqual(a,c)
            self.assertEqual([d,e,f], [None]*3)

    def test_outings_require_an_explicit_id_and_preserve_dated_photo_lineage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/"jpg").mkdir()
            jpeg = BytesIO()
            Image.new("RGB", (8,8)).save(jpeg, format="JPEG")
            occurrences = {}
            def stage(i, day, **extra):
                row = dict(kind="captured", created=day+"T00:00:00Z", **extra)
                card, _ = prep.stage_image(root, i, row, jpeg.getvalue(), self.key, internal=True,
                                           occurrences=occurrences)
                return card
            first = stage(1,"2025-02-01")
            other = stage(2,"2025-02-02")
            self.assertIsNone(first["event"])
            self.assertIsNone(other["event"])
            legacy = dict(first, event="V"+prep._token(self.key,"image-day|2025-02-01"))
            self.assertEqual(first["stable_id"], prep.stable_id(legacy,self.key))
            visit = stage(3,"2025-02-01",event="outing-a")
            self.assertEqual(visit["event"], stage(4,"2025-02-02",event="outing-a")["event"])
            self.assertNotEqual(visit["event"], stage(5,"2025-02-01",event="outing-b")["event"])


if __name__ == "__main__":
    unittest.main()
