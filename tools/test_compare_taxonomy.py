"""Post-freeze alignment tests. Both inventories are synthetic."""
from unittest import TestCase
import compare_taxonomy as ct


class CompareTopics(TestCase):
    def test_no_invented_parent_for_related_name(self):
        before={i:dict(id=i,subject=s,reason="WITHHELD",status="ask",refs=[15])
                for i,s in enumerate(("textiles","silks","linens"),1)}
        current={4:dict(id=4,subject="Textiles",why="WITHHELD",status="inferred")}
        matches=ct.match(before,current,None)
        counts=ct.summarize(matches,before,current)
        self.assertEqual(counts["scopes"],dict(same=1,none=2))
        self.assertEqual(counts["transitions"],{"ask to inferred":1,"ask to absent":2})

    def test_unresolved_collision(self):
        with self.assertRaises(ValueError):
            ct.match({}, {1:dict(subject="Jazz"), 2:dict(subject="jazz")}, None)

    def test_no_match_when_empty(self):
        d={1:dict(subject="snowshoeing",status="ask")}
        self.assertEqual(ct.match(d,{},None),[dict(id=1,target=0,scope="none")])
