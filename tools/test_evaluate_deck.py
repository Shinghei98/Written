"""No live data, no sleep. Exercise the opening and closing rules of one visit."""
import json
import unittest
from unittest.mock import Mock
from evaluate_deck import ORDER, evaluate, read_live


def feed(*arrivals):
    return evaluate([dict(seconds=t, ids=ids, sealed=i==len(arrivals)-1)
                     for i,(t,ids) in enumerate(arrivals)])


def trace():
    clock={name:i*10 for i,name in enumerate(ORDER)}
    last=clock["chatgpt"]
    ids=list(range(1,41))
    rows=[dict(event="start",schedule=clock,sources=15,cache_at_start=0,model="sample")]
    rows.extend(dict(event="connections",steps=i+1) for i in range(len(clock)))
    rows.extend([dict(event="attempt"),
                 dict(event="deck",t=last+26,count=40,ids=ids,playable_ids=ids[:30]),
                 dict(event="handoff",t=last+29),
                 dict(event="seal",t=last+30,count=40,ids=ids,playable_ids=ids[:30],
                      photos=dict(missing=0,uploaded=4),retained=2,claims=2,inputs=4),
                 dict(event="complete")])
    return rows


def read(rows, paste_s=0):
    path=Mock()
    path.read_text.return_value="\n".join(map(json.dumps,rows))
    return read_live(path,1,paste_s=paste_s)


class DeckTests(unittest.TestCase):
    def test_paste_and_delivery_time_count_against_strict_budget(self):
        rows=trace()
        rows[-2]["t"] -= 4
        rows[-3]["t"] -= 4
        self.assertTrue(read(rows,2.999)["passed"])
        result=read(rows,3)
        self.assertEqual(result["first_visible_s"],30)
        self.assertEqual(result["initial_cards"],30)
        self.assertFalse(result["passed"])
        self.assertTrue(result["continuous"])

    def test_missing_attempt_usage_is_unknown_and_cached_input_is_separate(self):
        rows=trace()
        self.assertIsNone(read(rows)["token_usage"]["input_tokens"])
        attempt=next(r for r in rows if r["event"]=="attempt")
        attempt["usage"]=dict(input_tokens=41,cached_input_tokens=13,output_tokens=8)
        rows.insert(-1,dict(event="attempt",usage=dict(input_tokens=4,output_tokens=2)))
        result=read(rows)
        self.assertEqual(result["reader_calls"],2)
        self.assertEqual(result["worker_after_last_s"],30)
        self.assertEqual(result["token_usage"],dict(input_tokens=45,cached_input_tokens=None,output_tokens=10))

    def test_old_candidate_lists_and_mixed_traces_cannot_certify_readiness(self):
        rows=trace()
        del rows[-2]["playable_ids"]
        result=read(rows)
        self.assertFalse(result["passed"])
        self.assertEqual(result["status"],"missing_playable_snapshots")
        self.assertIsNone(result["first_visible_s"])

    def test_unplayable_candidates_do_not_count(self):
        rows=trace()
        deck=next(r for r in rows if r["event"]=="seal")
        deck["playable_ids"]=deck["ids"][:29]
        result=read(rows)
        self.assertFalse(result["passed"])
        self.assertIsNone(result["first_visible_s"])
        self.assertIsNone(result["verified_first_s"])
        deck["playable_ids"].append(99)
        with self.assertRaises(ValueError):
            read(rows)

    def test_superseded_previews_never_add_up_and_short_final_goes_to_review(self):
        for size in (0,1,29):
            result=feed((1,list(range(1,30))),(3,list(range(30,59))),(5,list(range(1,size+1))))
            self.assertIsNone(result["first_visible_s"])
            self.assertFalse(result["passed"])
            self.assertEqual(result["swiped"],0)
            self.assertEqual(result["deferred_cards"],size)

    def test_elapsed_time_cannot_bypass_minimum(self):
        result=feed((1,[1]),(28,[2,3]),(31,[2,3,4]),(59,list(range(4,34))))
        self.assertEqual(result["first_visible_s"],59)
        self.assertEqual(result["initial_cards"],30)
        self.assertEqual(result["swipes"][0],dict(id=4,seconds=61))
        self.assertIsNone(feed((20,[]),(40,[4]),(41,[4]))["first_visible_s"])
        self.assertIsNone(feed((20,[1]),(25,[]),(31,[]))["first_visible_s"])

    def test_only_sealed_order_and_time_count(self):
        ids=list(range(30,0,-1))
        result=feed((1,[1,2]),(4,ids),(6,list(range(1,31))))
        self.assertTrue(result["passed"])
        self.assertEqual(result["first_visible_s"],6)
        self.assertEqual(result["initial_cards"],30)
        self.assertEqual(result["swipes"],[dict(seconds=6+2*n,id=n) for n in range(1,31)])
        self.assertEqual(result["closed_s"],66)
        self.assertEqual(len(result["deliveries"]),1)
        self.assertIsNone(feed((1,ids),(2,ids[:-1]))["first_visible_s"])

    def test_first_visible_strictly_before_thirty(self):
        ids=list(range(1,31))
        self.assertTrue(feed((29.999,ids))["passed"])
        self.assertFalse(feed((30,ids))["passed"])

    def test_reject_duplicate_card_or_missing_seal(self):
        with self.assertRaises(ValueError):
            feed((1,list(range(1,30))+[1]))
        with self.assertRaises(ValueError):
            evaluate([dict(seconds=1,ids=[1],sealed=False)])

    def test_long_rolling_sequence(self):
        arrivals=[(4+i*8,list(range(1,31+4*i))) for i in range(350)]
        result=feed(*arrivals)
        self.assertFalse(result["passed"])
        self.assertEqual(result["first_visible_s"],2796)
        self.assertEqual(result["swiped"],1426)
        self.assertEqual(result["deferred_cards"],0)
