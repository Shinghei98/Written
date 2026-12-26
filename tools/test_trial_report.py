"""Fictional phone sessions, private reports, and database snapshots only."""
import io
import json
import sys
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import trial_report as trial
import sol_workload as trace
import swipe_feedback
from test_swipe_feedback import packet, permission, response, OWNER, IMPORT


def row(step, ms, **attrs):
    return dict(run="test",step=step,ms=ms,**attrs)


BATCH = trace.phone_key(IMPORT)
TOKEN = "Q"+"d"*24
CARD = trace.phone_key(IMPORT,TOKEN)


def device():
    return [dict(event="paste",seconds=0),dict(event="connected",seconds=.8,run=BATCH),
            dict(event="deck",seconds=1.1,ids=list(range(30)),run=BATCH),
            dict(event="visible",seconds=1.3,rank=1,card=CARD,run=BATCH),
            dict(event="swipe",seconds=3,rank=1,card=CARD,remaining=29,run=BATCH),
            dict(event="ack",seconds=4,rank=1,card=CARD,run=BATCH)]


class Reports(TestCase):
    def test_worker_time_excludes_overlap_retries_do_not_double_count_evidence(self):
        events = [row("reader_start",0,reader=1,task="observe"),row("request_ready",1,reader=1,request="a"),
                  row("reader_start",2,reader=2,task="vision"),row("request_ready",3,reader=2,request="b"),
                  row("cli_launch",10,reader=1),row("cli_launch",15,reader=2),
                  row("cli_exit",20,reader=1),row("transport_failed",21,reader=1),
                  row("cli_launch",22,reader=1),row("turn.completed",24,reader=2,input_tokens=78),
                  row("cli_exit",25,reader=2),row("cli_exit",30,reader=1),
                  row("publication_start",31),row("write_start",32,selected=32,changed=32),
                  row("write_returned",33,playable=18),row("publication_committed",34,batch=BATCH,questions={},
                                                         cards=32),row("publication_start",35),
                  row("write_returned",36,playable=30),
                  row("publication_committed",37,batch=BATCH,questions={},cards=40)]
        t = trial.reports(events)["timing"]
        self.assertEqual(t["phases_ms"]["observation_model"],dict(wall=20,work=28,operations=3))
        self.assertEqual((t["first_worker_playable_ms"],t["first_30_worker_playable_ms"]),(34,37))
        self.assertEqual((t["sol_calls"],t["observation_calls"],t["model_calls"]),(0,3,3))
        self.assertEqual((t["failed_transports"],t["retries"],t["request_repeats"]),(1,1,0))
        self.assertEqual(t["tokens"],dict(input_tokens=78))
        self.assertIsNone(t["phone"])

    def test_seal_counts_once_and_does_not_imply_playable(self):
        t = trial.reports([row("seal_start",1),
            row("seal_committed",4,batch=BATCH,questions=[],cards=37)])["timing"]
        self.assertEqual((t["published_batches"], t["write_attempts"]), (1,1))
        self.assertEqual(t["final_deck_published_ms"], 3)
        self.assertIsNone(t["first_30_worker_playable_ms"])

    def test_observation_and_global_timing_are_separate(self):
        events = [row("reader_start",0,reader=1,task="observe"),
                  row("cli_launch",1,reader=1),row("cli_exit",4,reader=1),
                  row("reader_start",5,reader=2,task="fusion"),
                  row("cli_launch",6,reader=2),row("cli_exit",16,reader=2)]
        timing = trial.timing(events)
        self.assertEqual((timing["observation_calls"], timing["sol_calls"], timing["model_calls"]), (1,1,2))
        self.assertEqual({key: timing["phases_ms"][key]["wall"]
                          for key in ("observation_model", "Sol", "all_models")},
                         {"observation_model":3, "Sol":10, "all_models":13})

    def test_fusion_does_not_hide_source_failures(self):
        events = [row("inventory",0,prepared=dict(photos=["a","b","c","d"]),prewarm=False,
                      projected_duplicate_count=0,uploaded=4,cards_by_source=dict(photos=4)),
                  row("reader_start",1,reader=1,task="vision"),row("reader_start",2,reader=2,task="fusion"),
                  row("coverage",3,reader=1,rows=dict(photos=dict(missing=["a","b"],observed=["c"])),
                      claims={},rejected={"bad-observation":1}),
                  row("coverage",4,reader=2,rows=dict(photos=dict(uncited=["a"],cited=["b","c"])),
                      claims={"claim":["b","c"]},rejected={})]
        report = trial.coverage(events)
        self.assertEqual(report["sources"]["photos"]["extraction"],dict(missing=2,observed=1,unaccounted=1))
        self.assertEqual(report["sources"]["photos"]["investigation"],dict(cited=2,missing=1,unaccounted=1))
        self.assertEqual(report["uncaptured"],1)

    def test_literal_rows_and_shared_images_need_no_extra_review(self):
        events = [row("inventory",0,prepared=dict(photos=["a","b"],steam=["c","d"]),
                      literal=dict(steam=["c","d"]),projected_duplicate_count=0,uploaded=2,
                      cards_by_source=dict(photos=2,steam=2)),
                  row("reader_start",1,reader=1,task="vision"),
                  row("coverage",2,reader=1,rows=dict(photos=dict(observed=["a"])),claims={},rejected={}),
                  row("reused_visual",3,rows={"b":"a"}),
                  row("reader_start",4,reader=2,task="fusion"),
                  row("coverage",5,reader=2,rows=dict(photos=dict(cited=["a"],uncited=["b"]),
                                                   steam=dict(cited=["d"],uncited=["c"])),
                      claims={"claim":["a","d"]},rejected={})]
        report = trial.coverage(events)
        self.assertEqual((report["uncaptured"],report["claim_count"]), (0,1))
        for source, stage in (("photos","observed"),("steam","literal")):
            entry = report["sources"][source]
            self.assertEqual(entry["extraction"], {stage:2})
            self.assertEqual(entry["investigation"], dict(cited=1,uncited=1))
            self.assertEqual(entry["claims"], 1)

    def test_phone_join_and_eligibility(self):
        self.assertEqual(trace.phone_key("12345678-1234-4000-8000-123456789ABC","Q1234567890abcdef12345678"),
                         "fed4f04fd765d4c558720a87b7310837")
        c,_ = packet()
        owner,batch,qid,text,proof,_,answer,at,edited,favourite = response(c, favourite=True)
        db = Mock()
        db.execute.side_effect = [[(TOKEN,qid,text,proof,answer,at,1,False,edited,favourite)],[("add",1)]]
        receipt = proof["receipt"]
        manifest = dict(sha256="candidate",answer_versions={receipt:swipe_feedback.answer_version(receipt,at,True)},
                        targets=dict(interest=[receipt],experience=[]))
        history = trial.ledger(db,owner,batch,permission(),manifest,run="test")
        result = trial.reports([row("seal_committed",1,batch=BATCH,questions=["opaque"])],device(),history)
        self.assertNotIn(text,json.dumps(result))
        self.assertNotIn(str(owner),json.dumps(result))
        self.assertNotIn(TOKEN,json.dumps(result))
        self.assertEqual(result["learning"]["device"]["counts"]["swipe_without_receipt"],0)
        self.assertIn("unmatched_predictions",result["learning"]["warnings"])
        self.assertEqual(history["fitted"],dict(interest=1))
        self.assertTrue(next(iter(history["receipts"].values()))["favourite"])
        self.assertEqual(history["effective_answers"], {"yes": 1})
        self.assertEqual(history["effective_favourites"], 1)
        self.assertEqual(history["training_status"],{"eligible":1})
        self.assertEqual(history["edit_operations"],{"add":1})
        self.assertEqual(result["timing"]["phone"]["paste_to_30_received_s"],1.1)
        self.assertEqual(result["timing"]["phone"]["connection_to_visible_s"],.5)

    def test_hidden_answer_and_changed_token_cannot_be_misassigned(self):
        c,_ = packet()
        owner,batch,qid,text,proof,_,answer,at,edited,favourite = response(c)
        db = Mock()
        db.execute.side_effect = [[("replacement",qid,text,proof,answer,at,1,True,edited,favourite)],[]]
        history = trial.ledger(db,owner,batch,permission(),run="test")
        phone,_ = trial.phone_report(device(),BATCH,history)
        self.assertEqual(phone["counts"]["swipe_without_receipt"],1)
        self.assertEqual(history["effective_answers"],{})
        self.assertEqual(history["training_status"],{"hidden":1})
        self.assertIsNone(history["fitted"])

    def test_reject_other_batches_and_partial_phone(self):
        with self.assertRaises(ValueError):
            trial.reports([row("job_started",1,batch=BATCH),row("job_started",2,batch="other")])
        with self.assertRaises(ValueError):
            trial.reports([row("job_started",1,batch="other")],device())
        with self.assertRaises(ValueError):
            trial.reports([row("job_started",1,batch=BATCH)],device()[1:])

    def test_cli_creates_three_private_files_without_db_or_model(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            (root/"sol-workload.jsonl").write_text(json.dumps(row("job_started",1,batch=BATCH)))
            phone = root/"device.jsonl"
            phone.write_text("\n".join(map(json.dumps,device())))
            with patch.object(sys,"argv",["trial_report",path,"--phone",str(phone)]),redirect_stdout(io.StringIO()):
                trial.main()
            self.assertEqual(len(list(root.glob("trial-*.json"))),3)
            for report in root.glob("trial-*.json"):
                self.assertFalse(report.stat().st_mode & 0o077)
                parsed = json.loads(report.read_text())
                self.assertEqual(parsed["run"],BATCH)
                self.assertIn("incomplete_job",parsed["warnings"])
                self.assertIn("feedback_not_checked",parsed["warnings"])

