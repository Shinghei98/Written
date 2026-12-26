"""Offline contracts for publishing one model replay alongside an existing deck."""
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import memory_refresh as memory
from written_ontology.v1 import memory_terms
from written_ontology.v1.claims import Proposition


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
        rows = [("old","interest","Original","o",None,None,"a"*64,[],True),
                ("edited","interest","지수",None,None,None,None,[],False)]
        current = Mock()
        current.fetchone.return_value = (True,)
        ordinal = Mock()
        ordinal.fetchone.return_value = (2,)
        self.db.execute.side_effect = [None,current,rows,[("Do you like Indigo Quartet?",None)],ordinal,None]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), self.items[-1:])
        statement, values = self.db.execute.call_args.args
        self.assertIn("insert into private.personality_claims",statement)
        self.assertEqual((values[1],values[2],values[6],values[-1]),("fresh",3,"tentative","b"*64))
        self.assertEqual((values[-3].obj,values[-2]),(["Works & franchises"],62))
        self.db.execute.side_effect = [None,current,rows+[("fresh","experience","Indigo Quartet","fresh",
                                                         None,None,"b"*64,[],True)],
                                       [("Do you like Indigo Quartet?",None)],ordinal]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), [])

    def test_typed_refresh_preserves_scoped_title_and_action(self):
        term = "a"*64
        for cid,label,action in (("already-watched","North Tower","watched"),("read","North Tower","read"),
                                 ("watched-sequel","Tower Winter","watched"),("retell","Tower Winter","watched")):
            self.candidate(cid,"experience",label)
            self.items[-1].update(term_id=term,term_label="North Tower",term_action=action)
        current, ordinal = Mock(), Mock()
        current.fetchone.return_value = (True,)
        ordinal.fetchone.return_value = (1,)
        self.db.execute.side_effect = [None,current,[("old","experience","North Tower","r",term,"watched","a"*64,[],True)],
                                       [("Have you watched North Tower?",None)],ordinal,None,None]
        added = memory.publish(self.db,"owner",self.job,self.refresh)
        self.assertEqual([c["id"] for c in added], ["read","watched-sequel"])
        self.assertEqual(self.db.execute.call_args.args[1][-6:-3], (term,"North Tower","watched"))

    def test_new_noncard_key_respects_exact_historical_edits_and_swipes(self):
        def typed(name,action,family="work",heading="North Tower"):
            kind = "experience" if action else "interest"
            origin = dict(id=name+action+family,kind=kind,label=name,
                ontology=dict(type=family,term=name,relationship=kind,action=action,
                              parent="",domain="",basis="observed"))
            decision = {"memory_term":heading}
            key = memory_terms.proposition_id(origin,decision)
            self.candidate(key,kind,name)
            self.items[-1].update(memory_terms.term_identity(origin,decision=decision))
            self.refresh.origins[key] = [origin]
            subject = memory_terms.term_id(family,name)
            return Proposition(subject,kind,action).key("owner")

        watch = typed("North Tower Winter","watched")
        read = typed("North Tower Winter","read")
        liked = typed("North Tower","")
        stale = typed("North Tower Spring","read")
        typed("North Tower Winter","")
        typed("North Tower","",family="place")
        typed("North Tower Autumn","watched")
        # Original label-only legacy rows are recoverable solely from the
        # matching immutable report and receipt. Display edits can outlive the row.
        self.refresh.previous_propositions.update({
            ("legacy","old-receipt","a"*64):("K"+read[:32],()),
            ("stale","different-receipt","a"*64):("K"+stale[:32],())})
        rows = [("legacy","experience","North Tower Winter","old-receipt",None,None,"a"*64,[],False),
                ("legacy","experience","My correction",None,None,None,None,[],False),
                ("K"+liked[:32],"interest","North Tower","hidden-receipt",None,None,"d"*64,[],False),
                ("stale","experience","North Tower Spring","outdated",None,None,"a"*64,[],True)]
        current, ordinal = Mock(), Mock()
        current.fetchone.return_value = (True,)
        ordinal.fetchone.return_value = (3,)
        self.db.execute.side_effect = [None,current,rows,[("Have you watched North Tower Winter?",watch)],ordinal,
                                       None,None,None,None]
        added = memory.publish(self.db,"owner",self.job,self.refresh)
        self.assertEqual(added,self.items[3:])

    def test_backfill_updates_only_exact_unassigned_claim_receipts(self):
        claim = dict(claim_id="K1",receipt="r",kind="experience",label="Tower Winter",
                     report_sha256="b"*64,evidence_ids=["e1"],term_action="read")
        term = dict(term_id="c"*64,term_label="North Tower",claims=[claim])
        manifest = dict(owner="owner",import_id="import",deck_digest="a"*64,terms=[term])
        current = Mock()
        current.fetchone.return_value = (True,)
        self.db.execute.side_effect = [None,current,Mock(rowcount=1)]
        self.assertEqual(memory.backfill_terms(self.db,"owner",self.job,manifest), 1)
        statement,(payload,owner,digest) = self.db.execute.call_args.args
        self.assertEqual(payload.obj, [dict(claim,term_id=term["term_id"],term_label=term["term_label"])])
        self.assertEqual((owner,digest), ("owner","a"*64))
        self.assertIn("c.term_id is null", statement)
        with self.assertRaisesRegex(ValueError,"Wrong Personality"):
            memory.backfill_terms(self.db,"another owner",self.job,manifest)
        self.db.execute.side_effect = [None,current]
        with self.assertRaisesRegex(ValueError,"Ambiguous term"):
            memory.backfill_terms(self.db,"owner",self.job,dict(manifest,terms=[term,term]))

    def test_composer_and_performer_refreshes_remain_distinct(self):
        tag = dict(type="person",term="Silver Light",relationship="interest",action="",domain="Music",
                   parent="",basis="observed")
        for role in ("performer","composer"):
            origin = dict(id=role, label="Silver Light",kind="interest",ontology=tag)
            decision = dict(memory_term="Silver Light",list_class=role)
            key = memory_terms.proposition_id(origin,decision)
            self.candidate(key,"interest",origin["label"])
            self.refresh.origins[key] = [origin]
            self.items[-1].update(memory_terms.term_identity(origin,decision=decision),
                                  memory_lists=[memory.memory_lists.SECTIONS[role+"s"]])
        artist, composer = self.items
        prior = ("legacy","interest",artist["label"],"r",artist["term_id"],"","a"*64,artist["memory_lists"],True)
        current, ordinal = Mock(), Mock()
        current.fetchone.return_value = (True,)
        ordinal.fetchone.return_value = (1,)
        self.db.execute.side_effect = [None,current,[prior],[],ordinal,None]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), [composer])
        self.db.execute.side_effect = [None,current,[],[],ordinal,None,None]
        self.assertEqual(memory.publish(self.db,"owner",self.job,self.refresh), [artist,composer])

    def test_backfill_command_is_offline_by_default(self):
        result = {"claims_before":3,"terms":[{"claims":[1,2]}]}
        with (patch("replay_memory_terms.replay",return_value=result) as replay,
              patch("personality_worker.Project",side_effect=AssertionError("offline only")),
              patch("builtins.print") as output):
            memory.main(["original","replay"])
        replay.assert_called_once()
        output.assert_called_once_with("2 of 3 archived claims have a verified term.")

    def test_regroup_pins_download_and_preserves_archived_control(self):
        import personality_worker as worker
        root = Path(self.enterContext(TemporaryDirectory()))
        objects, export = root/"objects", root/"export"
        objects.mkdir()
        export.mkdir()
        marker = worker.ex.IMPORT
        (objects/marker).write_bytes(b"old")
        (export/"consent.json").write_bytes(b"old")
        (objects/"p.jpg").write_bytes(b"pic")
        anchor = {"files":{marker:["a",3],"p.jpg":["other",3]}}
        live = {**anchor["files"], marker:["b",5]}
        project = Mock(owner="owner")
        project.storage.root = "owner/new-folder"
        project.connection.side_effect = lambda **kw: nullcontext(self.db)
        project.control_files.return_value = {marker:live[marker]}
        project.download.side_effect = lambda path, name: path.write_bytes(b"newer")
        project.files.return_value = live
        locked = dict(live)
        def snapshot(query, params):
            if "for share" in query:
                self.assertIn("private.import_storage_root", query)
                self.assertCountEqual(params[1], ["owner/new-folder/" + k for k in live])
                return [(k, *v) for k, v in locked.items()]
            return Mock()
        self.db.execute.side_effect = snapshot
        def checked(view, **kwargs):
            self.assertEqual(view.storage(project.owner,marker), b"newer")
            self.assertEqual(kwargs, dict(owner_id=project.owner, recheck=export, memory_regroup=True))
        with (patch.object(worker.Live,"ready"),patch.object(worker.ex,"run",side_effect=checked),
              patch("source_verification._expiry",return_value=None),patch.object(memory,"backfill_terms") as fill):
            memory._apply_regroup(project,root,self.job,anchor,{})
            fill.assert_called_once()
            for field in (marker,"p.jpg"):
                locked[field] = ["changed",live[field][1]]
                with self.assertRaisesRegex(ValueError,"pinned source object"):
                    memory._apply_regroup(project,root,self.job,anchor,{})
                locked[field] = live[field]
            project.download.side_effect = lambda path,name: path.write_bytes(b"shorter than metadata")
            with self.assertRaisesRegex(ValueError,"size changed"):
                memory._apply_regroup(project,root,self.job,anchor,{})
            fill.assert_called_once()
        self.assertEqual((objects/marker).read_bytes(), b"old")

    def test_regroup_locks_only_storage_files_and_rechecks_frozen_manifest(self):
        import personality_worker as worker
        root = Path(self.enterContext(TemporaryDirectory()))
        objects, export = root/"objects", root/"export"
        objects.mkdir()
        export.mkdir()
        marker = worker.ex.IMPORT
        manifest = worker.source_files.MANIFEST
        doc = dict(visibility="visible-only-v1", photos=[])
        live = worker.CutoffFiles({marker:["a",3]},doc,{})
        (objects/marker).write_bytes(b"old")
        (export/"consent.json").write_bytes(b"old")
        (objects/manifest).write_bytes(live.manifest)
        anchor = {"files":dict(live)}
        project = Mock(owner="owner")
        project.storage.root = "owner/folder"
        project.connection.side_effect = lambda **kw: nullcontext(self.db)
        project.control_files.return_value = {marker:live[marker]}
        project.download.side_effect = lambda path, name: path.write_bytes(b"old")
        project.files.return_value = live
        def snapshot(query, params):
            if "for share" in query:
                self.assertEqual(params[1], ["owner/folder/" + marker])
                return [(marker, *live[marker])]
            return Mock()
        self.db.execute.side_effect = snapshot
        with (patch.object(worker.Live,"ready"),patch.object(worker.ex,"run"),
              patch("source_verification._expiry",return_value=None),patch.object(memory,"backfill_terms") as fill):
            memory._apply_regroup(project,root,self.job,anchor,{})
            fill.assert_called_once()
            (objects/manifest).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "frozen photo manifest"):
                memory._apply_regroup(project,root,self.job,anchor,{})
            fill.assert_called_once()
        self.assertEqual((export/"consent.json").read_bytes(), b"old")

    def test_moved_deck_or_wrong_account_stops_before_writes(self):
        current = Mock()
        current.fetchone.return_value = (False,)
        self.db.execute.side_effect = [None,current]
        with self.assertRaisesRegex(ValueError,"completed deck changed"):
            memory.publish(self.db,"owner",self.job,self.refresh)
        with self.assertRaisesRegex(ValueError,"Wrong Personality"):
            memory.prune_equivalents(self.db,"someone else",self.job,self.refresh)
        self.assertEqual(self.db.execute.call_count,2)
