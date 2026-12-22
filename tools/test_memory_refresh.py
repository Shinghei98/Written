"""Offline contracts for publishing one model replay alongside an existing deck."""
from unittest import TestCase
from unittest.mock import Mock

import memory_refresh as memory


class MemoryRefreshTests(TestCase):
    def setUp(self):
        self.db = Mock()
        self.job = {"import_id":"import","revision":"v"}
        self.items = []
        self.refresh = memory.Refresh("owner","import","a"*64,"b"*64,self.items,{},
            ({"new_id":"paraphrase","new_receipt":"p","original_id":"old","original_receipt":"o"},))

    def candidate(self, cid, kind, label, receipt=None):
        self.items.append(dict(id=cid,kind=kind,label=label,receipt=receipt or cid,
            confidence="tentative",reason="Separate selection.",model="synthetic",
            evidence=[dict(id="E1",source="library",action="saved",context="A record",date="")]))

    def test_retry_skips_existing_edits_aliases_swipes_and_reviewed_paraphrases(self):
        self.candidate("old","interest","Different wording")
        self.candidate("new-alias","interest","Jisoo (지수)")
        self.candidate("s","interest","Indigo Quartet")
        self.candidate("paraphrase","interest","Other words","p")
        self.candidate("fresh","experience","Indigo Quartet")
        self.items[-1].update(memory_lists=["Works & franchises"],evidence_score=62)
        rows = [("old","interest","Original","o"), ("edited","interest","지수",None)]
        current = Mock()
        current.fetchone.return_value = (True,)
        ordinal = Mock()
        ordinal.fetchone.return_value = (2,)
        self.db.execute.side_effect = [None,current, rows, [("Do you like Indigo Quartet?",)],ordinal,None]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), self.items[-1:])
        statement, values = self.db.execute.call_args.args
        self.assertIn("insert into private.personality_claims",statement)
        self.assertEqual((values[1],values[2],values[6],values[-1]),("fresh",3,"tentative","b"*64))
        self.assertEqual((values[-3].obj,values[-2]),(["Works & franchises"],62))
        self.db.execute.side_effect = [None,current, rows+[("fresh","experience","Indigo Quartet","fresh")],
                                       [("Do you like Indigo Quartet?",)],ordinal]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), [])

    def test_moved_deck_or_wrong_account_stops_before_writes(self):
        current = Mock()
        current.fetchone.return_value = (False,)
        self.db.execute.side_effect = [None,current]
        with self.assertRaisesRegex(ValueError,"completed deck changed"):
            memory.publish(self.db,"owner",self.job,self.refresh)
        with self.assertRaisesRegex(ValueError,"Wrong Personality"):
            memory.prune_equivalents(self.db,"someone else",self.job,self.refresh)
        self.assertEqual(self.db.execute.call_count,2)
