"""Private imports fail closed on unchecked data, mutation or aliasing."""
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(root / folder) for folder in (
    "aws/private_sol", ".", "tools", "semantic/src", "aws/campus", "aws/campus/inference",
    "aws/campus/profile", "aws/experiments/nova",
)]
import provision


class Imports(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(provision, "ROOT",self.path))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.rows = [
            ("steam","Games",[
                dict(source="steam", id=id, action="Game in library",context=context,
                     date=None,event="original-event")
                for id,context in [("original-first","Board game"),("original-second","Tile puzzle")]]),
            ("combined","Personality",[dict(source="chatgpt", id="original-third",event=None,
                action="Unverified AI interpretation",context="puzzles",date=None)])]

    def test_only_explicit_and_immutable(self):
        def mutated(src,cards):
            cards[0]["context"]="changed"
            return True
        for guard in (lambda *_:False,lambda *_:None,mutated):
            with self.assertRaises(ValueError):
                provision.bundle("test",self.rows,guard,True)
            self.assertFalse(list(self.path.iterdir()))

    def test_random_scoped_projection(self):
        original=deepcopy(self.rows)
        a,b=[provision.bundle(name,self.rows,lambda *_:True,simulation=True) for name in ("one","two")]
        self.assertEqual(self.rows,original)
        self.assertNotEqual(a["owner"],b["owner"])
        self.assertNotIn("original-",str(a))
        first,second=a["stages"][0]["cards"]
        self.assertNotEqual(first["id"],second["id"])
        self.assertEqual(first["event"],second["event"])
        self.assertNotEqual(second["event"],b["stages"][0]["cards"][1]["event"])
        self.assertEqual((self.path/"one/token").stat().st_mode&0o777,0o600)
        with self.assertRaises(FileExistsError):
            provision.bundle("one", self.rows,lambda *_:True,False)

    def test_order_and_cross_source_duplicates(self):
        with self.assertRaises(ValueError):
            provision.bundle("test",self.rows[::-1],lambda *_:True,True)
        self.rows[1][2][0]["id"]=self.rows[0][2][0]["id"]
        with self.assertRaises(ValueError):
            provision.bundle("test",self.rows,lambda *_:True,True)

    def test_full_discovery_requires_an_exclusive_opt_in(self):
        def bundle(name, **flags):
            return provision.bundle(name,self.rows,lambda *_:True,True,**flags)
        self.assertNotIn("selection",bundle("default"))
        self.assertEqual(bundle("prior",consolidated=True)["selection"],"consolidated-v1")
        self.assertEqual(bundle("new",breadth=True)["selection"],"breadth-v1")
        for flags in [dict(breadth=1)]+[dict(breadth=True,**{name:True})
                                      for name in ("comparative","discovery","adaptive","consolidated")]:
            with self.subTest(flags=flags),self.assertRaises(ValueError):
                bundle("invalid",**flags)
            self.assertFalse((self.path/"invalid").exists())


if __name__=="__main__":
    unittest.main()
