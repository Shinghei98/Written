"""Fictional receipt to private learning checks. No service credentials or calls."""
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
from uuid import UUID

import swipe_feedback as sf
import swipe_receipts as sr
from source_files import HISTORICAL_READERS, job_folder
from test_run_sol_analysis import OWNER, IMPORT

REV = "a"*64


def example():
    records = [dict(id=f"E{i}", source="photos", context=f"fictional record {i}",
                    action="Saved", event="one") for i in range(3)]
    text = "Do you like ceramics?"
    q = dict(id=sr.question_id(text), question=text, intent="concept_preference",
             evidence_ids=["E0","E1"], originals=["A","B"])
    originals, claims = [], []
    for i, key in enumerate(q["originals"]):
        link = dict(candidate="candidate"+str(i), claim_id="C"+str(i), evidence_ids=["E"+str(i)])
        originals.append(dict(id=key,bindings=[link], evidence_ids=link["evidence_ids"]))
        claims.append(dict(id=link["claim_id"], ids=link["evidence_ids"]))
    raw = sr._json(dict(model=sr.MODEL, questions=originals, claims=claims,evidence=records)).encode()
    deck = dict(questions=[q],version="synthetic",prediction_sha256=sr.sha256(raw).hexdigest())
    return q, raw, deck


def packet():
    q, raw, deck = example()
    digest = deck["prediction_sha256"]
    trace = sr.final_traces(raw,digest,deck,stage="sealed")[q["id"]]
    card = sr.bind(dict(q,_trace=trace),OWNER,IMPORT,REV,digest)
    return card, raw


def response(card, answer="yes", *, alias=None, day=1, edited=False, favourite=False):
    return (UUID(OWNER),UUID(IMPORT),card["id"],card["question"],card["provenance"],
            alias or card["concept_key"],answer,datetime(2026,1,day,tzinfo=timezone.utc),edited,favourite)


def review(n, operation, *, source="K", revision=REV, owner=OWNER):
    return (UUID(owner), f"{source}{n:032x}", UUID(int=n), revision, "c"*64,
            "d"*64 if source == "K" else None, "interest", operation)


def database(swipes=(), reviews=()):
    db = Mock()
    db.execute.side_effect = lambda query, params: {sf.HISTORY: swipes, sf.REVIEWS: reviews}[query]
    return db


def permission():
    return dict(owner=OWNER,split="development",collaborator=True,card_training=True,
                inputs={REV:dict(purpose="training",sources=["photos"])})


def previews(owner=OWNER, revision=REV, *, mixed=False):
    import card_delivery
    from test_composition_contract import finding, packet as direct
    row = dict(id="e", source="photos", action="Saved", context="Pottery workshop",
               date="2025-04-02", event="outing")
    rows = [row]
    if mixed:
        rows.append(dict(row, id="other", source="youtube", context="Wheel tutorial"))
    data, _ = direct(rows, finding("activity", "pottery making", 1, enjoyment="targeted"))
    with TemporaryDirectory() as folder:
        questions, _ = card_delivery.sealed(sr._json(data).encode(), sr.digest(data), folder, lambda:None, (), owner=owner)
    # Construct the archived receipt shape solely to exercise historical answer reads.
    for q in questions:
        proof = q["_trace"]
        proof.update(stage="preview", prediction_sha256=None)
        for b in proof["bindings"]:
            b.update(model=sr.MODEL, request_sha256=proof["request_sha256"], sources=["photos"],
                     response_sha256=proof["response_sha256"], scope_sha256=sr.digest(rows))
    return [sr.bind(q, owner, IMPORT, revision, None) for q in questions]


class Receipts(TestCase):
    def test_explicit_independent_preview_grant_is_limited_to_the_exact_previously_clean_selection(self):
        tried, liked = previews()
        proof = tried["provenance"]
        grant = permission()
        grant["inputs"][REV]["sources"].append("youtube")
        self.assertEqual(sf.training_status(proof,None), "missing_grant")
        self.assertEqual(sf.training_status(proof,grant), "restricted_source")
        grant["inputs"][proof["receipt"]] = dict(purpose="training",preview_revision=REV,sources=["photos"])
        self.assertEqual(sf.training_status(proof,grant), "eligible")
        self.assertEqual(sf.training_status(proof,dict(grant,split="evaluation")), "held_out")
        # Real SQL selects only the approved receipt. Even if other responses
        # reach the projection they cannot borrow that authorization.
        db = database([response(tried),response(liked)])
        labels, counts = sf.collect(db,{"p":grant},"development")
        db.execute.assert_called_once_with(sf.HISTORY,(UUID(OWNER),[proof["receipt"]]))
        self.assertEqual(counts["excluded_grants"],{"restricted_source":1})
        self.assertEqual(counts["excluded_responses"],{"restricted_source":1})
        self.assertEqual(len(labels),1)
        label, = labels
        self.assertEqual(label["card"]["evidence"],proof["receipt"])
        self.assertEqual(sf.learning.target(label,"experience"),1)
        self.assertIsNone(sf.learning.target(label,"interest"))
        self.assertIn("strength/"+proof["strength"],sf.learning.features(label["card"]))
        self.assertIn("sources/single",sf.learning.features(label["card"]))
        self.assertFalse(sf.claim_reviews(db,{"p":grant},"development")[0])
        db.execute.assert_called_once()
        # A conditional child depends on its parent. The later full revision
        # and a restricted preview can never be narrowed to their citations.
        for wire in (liked,previews(mixed=True)[0]):
            trace = wire["provenance"]
            grant["inputs"][trace["receipt"]] = grant["inputs"][proof["receipt"]]
            self.assertIsNone(sf.project(response(wire),"p",grant))
        grant["inputs"][REV]["purpose"] = "internal_recall"
        self.assertIsNone(sf.project(response(tried),"p",grant))
        grant["inputs"].pop(REV)
        grant["inputs"][proof["receipt"]]["preview_revision"] = "b"*64
        self.assertIsNone(sf.project(response(tried),"p",grant))

    def test_manifest_records_only_effective_fitted_receipts_and_tracks_edits(self):
        from trial_report import study_files
        second = "b"*64
        roster = {"first":permission(),
                  "second":dict(permission(),owner=IMPORT,inputs={second:permission()["inputs"][REV]})}
        a,b = previews()
        c,d = previews(IMPORT,second)
        db = Mock()
        rows = {UUID(OWNER):[response(a), response(b,"neutral")],
                UUID(IMPORT):[(UUID(IMPORT),*response(card)[1:]) for card in (c,d)]}
        db.execute.side_effect = lambda q,p: rows[p[0]] if q==sf.HISTORY else []
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            sf.write(root/("roster"+sf.SUFFIX), roster)
            candidate = sf.rebuild(db,root)
            path = root/("testflight-manifest"+sf.SUFFIX)
            manifest = sf.load(path)
            ra,rb,rc,rd = [x["provenance"]["receipt"] for x in (a,b,c,d)]
            self.assertEqual(manifest["sha256"],candidate["sha256"])
            self.assertEqual(manifest["version"],sf.learning.VERSION)
            weights = sf.load(root/("testflight-candidate"+sf.SUFFIX))
            digest = weights.pop("sha256")
            self.assertEqual(digest,sf.learning.digest(weights))
            self.assertEqual(weights["manifest_sha256"],
                             sf.learning.digest({k:manifest[k] for k in ("targets","answer_versions")}))
            self.assertEqual(manifest["targets"],dict(interest=[],experience=sorted([ra,rc]),
                             non_neutral=sorted([ra,rb,rc,rd])))
            self.assertEqual(candidate["tasks"]["interest"],dict(labels=1,people=1,fitted_labels=0))
            self.assertEqual(path.stat().st_mode & 0o077,0)
            self.assertNotIn(OWNER,path.read_text())
            self.assertNotIn(a["question"],path.read_text())
            for vote in ("neutral","yes","no"):
                self.assertNotIn(sr._json(vote),path.read_text())
            self.assertEqual(study_files(root,UUID(OWNER)),(roster["first"],manifest))
            sf.write(path,dict(manifest,targets=dict(manifest["targets"],interest=[rb])))
            with self.assertRaisesRegex(ValueError,"manifest"):
                study_files(root,UUID(OWNER))
            edit = response(b,"no",day=2,edited=True)
            rows[UUID(OWNER)].append(edit)
            revised = sf.rebuild(db,root)
            changed = sf.load(path)
            self.assertNotEqual(candidate["sha256"],revised["sha256"])
            self.assertEqual(changed["targets"]["interest"],sorted([rb,rd]))
            self.assertEqual(changed["answer_versions"][rb],sf.answer_version(rb,edit[7]))
            self.assertNotEqual(changed["answer_versions"][rb],manifest["answer_versions"][rb])
            # Removing a participant takes us below 2. Do not retain stale credit.
            sf.write(root/("roster"+sf.SUFFIX), {"first":permission()})
            sf.rebuild(db,root)
            self.assertEqual(sf.load(path)["answer_versions"],{})
            self.assertFalse(any(sf.load(path)["targets"].values()))

    def test_source_inventory_is_unioned_with_binding_and_dependency_sources(self):
        c,_ = packet()
        proof = c["provenance"]
        for field in ("inventory_sources", "dependencies", "bindings"):
            mixed = dict(proof)
            if field == "bindings":
                mixed[field] = [dict(b, sources=["photos","spotify"]) for b in proof[field]]
            else:
                mixed[field] = ["photos","google_calendar"]
            mixed.pop("receipt")
            mixed["receipt"] = sr.digest(mixed)
            labels, stats = sf.collect(database([response(dict(c, provenance=mixed))]),
                                       {"p":permission()},"development")
            self.assertEqual(labels,[])
            self.assertEqual(stats["excluded_responses"],{"restricted_source":1})

    def test_policy_swipe_retains_ratings_and_never_invents_an_interest(self):
        q, raw, deck = example()
        text = "Have you ever watched Skyline?"
        q.update(id=sr.question_id(text), intent="screen_experience", question=text)
        trace = sr.final_traces(raw,deck["prediction_sha256"],deck,stage="refresh")[q["id"]]
        trace.update(policy=dict(policy_version="written-card-policy-v1",category="screen"),
                     selection="written-card-policy-v1", dimensions=dict.fromkeys(sf.learning.DIMENSIONS,"medium"))
        c = sr.bind(dict(q,_trace=trace),OWNER,IMPORT,REV,deck["prediction_sha256"])
        labels,_ = sf.collect(database([response(c)]),{"p1":permission()},"development")
        card = labels[0]["card"]
        self.assertEqual((card["family"],card["dimensions"]),("screen",trace["dimensions"]))
        self.assertIsNone(sf.learning.target(labels[0],"interest"))

    def test_merged_question_two_verified_links_and_only_cited_records(self):
        c, raw = packet()
        receipt = c["provenance"]
        self.assertEqual([b["original"] for b in receipt["bindings"]],["A","B"])
        self.assertNotIn("fictional record",sr._json(c))
        with TemporaryDirectory() as path:
            root = Path(path)
            (root/"scope.json").write_text(sr._json(dict(owner_id=OWNER)))
            sealed = job_folder(root,dict(import_id=IMPORT,revision=REV))/"sealed"
            sealed.mkdir(parents=True)
            report = sealed/"predictions.json"
            report.write_bytes(raw)
            args = (root,OWNER,IMPORT,c["id"],c["question"],receipt)
            self.assertEqual([e["id"] for e in sr.load_evidence(*args)],["E0","E1"])
            report.write_bytes(raw+b" ")
            with self.assertRaises(ValueError):
                sr.load_evidence(*args)

    def test_pre_compaction_report_can_explain_an_old_swipe_but_cannot_resume(self):
        c, raw = packet()
        job = dict(import_id=IMPORT,revision=REV)
        self.assertIn("global-investigation-v3", HISTORICAL_READERS)
        self.assertIn("global-investigation-v4", HISTORICAL_READERS)
        for generation in (True, "v8", *HISTORICAL_READERS):
            self.check_prior_generation(generation, c, raw, job)

    def check_prior_generation(self, generation, c, raw, job):
        with TemporaryDirectory() as path:
            root = Path(path)
            (root/"scope.json").write_text(sr._json(dict(owner_id=OWNER)))
            old = job_folder(root,job,historical=generation)/"sealed"
            old.mkdir(parents=True)
            (old/"predictions.json").write_bytes(raw)
            self.assertFalse(job_folder(root,job).exists())
            args = (root,OWNER,IMPORT,c["id"],c["question"],c["provenance"])
            self.assertEqual([r["id"] for r in sr.load_evidence(*args)], ["E0","E1"])
            fresh = job_folder(root,job)/"sealed"
            fresh.mkdir(parents=True)
            (fresh/"predictions.json").write_bytes(raw+b" ")
            self.assertEqual([r["id"] for r in sr.load_evidence(*args)], ["E0","E1"])
            (old/"predictions.json").write_bytes(raw+b" ")
            with self.assertRaises(ValueError):
                sr.load_evidence(*args)

    def test_changed_identity_model_source_or_selection_fails(self):
        c,_ = packet()
        p = c["provenance"]
        for k in ("model","owner","question_id","import_id","implementation","revision","deck_sha256"):
            with self.assertRaises(ValueError):
                sr.verify(dict(p,**{k:"changed"}),OWNER,IMPORT,c["id"],c["question"])
        with self.assertRaises(ValueError):
            sr.verify(p,OWNER,IMPORT,c["id"],c["question"].upper())
        q, raw, deck = example()
        for ids in (["E2"],["E1","E1"],["outside"]):
            with self.assertRaises(ValueError):
                sr.final_traces(raw,deck["prediction_sha256"],dict(deck,questions=[
                    dict(q,evidence_ids=ids)]),stage="refresh")

    def test_separate_training_grant_and_current_history(self):
        c,_ = packet()
        db = database([response(c)] * 2)
        grant = permission()
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            path=folder/("roster"+sf.SUFFIX)
            sf.write(path,{"p1":grant})
            model=sf.rebuild(db,folder)
            for query in (sf.HISTORY, sf.REVIEWS):
                self.assertIn("private.collaborators", query)
                db.execute.assert_any_call(query, (UUID(OWNER), [REV]))
            self.assertEqual(model["tasks"]["interest"]["labels"],1)
            revised=sf.rebuild(database([response(c,"neutral",edited=True)]),folder)
            self.assertEqual(revised["tasks"]["interest"]["labels"],0)
            self.assertEqual(revised["tasks"]["non_neutral"]["labels"],1)
            self.assertNotEqual(model["sha256"],revised["sha256"])
            empty=sf.rebuild(database(),folder)
            self.assertEqual(empty["tasks"]["non_neutral"]["labels"],0)
            raw=(folder/("testflight-candidate"+sf.SUFFIX)).read_text()
            for s in (OWNER,IMPORT,c["question"],"fictional record"):
                self.assertNotIn(s,raw)

    def test_no_training_by_default_or_when_sources_excluded(self):
        db = Mock()
        for bad in (dict(permission(),card_training=False),dict(permission(),collaborator=False),
                    dict(permission(),inputs={}),dict(permission(),inputs={REV:dict(
                         purpose="internal_recall",sources=["photos"])}),
                    *(dict(permission(), inputs={REV:dict(purpose="training",sources=["photos", source])})
                      for source in ("youtube", "spotify", "google_calendar", "unknown"))):
            self.assertFalse(sf.collect(db,{"p1":bad},"development")[0])
            self.assertFalse(sf.claim_reviews(db,{"p1":bad},"development")[0])
        db.execute.assert_not_called()
        c,_ = packet()
        grant = permission()
        grant["inputs"][REV]["sources"] = ["apple_music"]
        self.assertIsNone(sf.project(response(c),"p1",grant))

    def test_receipt_for_an_experience_is_not_an_interest_label(self):
        q, raw, deck=example()
        text="Have you ever tried ceramics?"
        q.update(id=sr.question_id(text),intent="activity_experience",question=text)
        trace = sr.final_traces(raw,deck["prediction_sha256"],deck,stage="refresh")[q["id"]]
        c=sr.bind(dict(q,_trace=trace),OWNER,IMPORT,REV,deck["prediction_sha256"])
        db=Mock()
        db.execute.return_value=[response(c)]
        labels,_=sf.collect(db,{"p1":permission()},"development")
        self.assertEqual(labels[0]["card"]["events"],1)
        self.assertIsNone(sf.learning.target(labels[0],"interest"))

    def test_latest_explicit_answer_by_alias_keeps_original_receipt(self):
        first, _ = packet()
        q, raw, deck = example()
        wording = "Do you like pottery?"
        q.update(id=sr.question_id(wording), question=wording)
        digest = deck["prediction_sha256"]
        trace = sr.final_traces(raw,digest,deck,stage="refresh")[q["id"]]
        second = sr.bind(dict(q,_trace=trace),OWNER,IMPORT,REV,digest)
        self.assertNotEqual(first["concept_key"], second["concept_key"])
        alias = first["concept_key"]
        edit = response(second, "no", alias=alias, day=2, edited=True)
        grant = permission()
        self.assertEqual(sf.project(edit,"p1",grant)[1]["origin"],"edit")
        rows = [edit, response(first), edit]
        labels, _ = sf.collect(database(rows), {"p1":grant}, "development")
        self.assertEqual([x["response"] for x in labels], ["no"])
        self.assertEqual(labels[0]["card"]["concept"], alias)
        self.assertEqual(labels[0]["card"]["evidence"], second["provenance"]["receipt"])
        self.assertEqual(sf.learning.target(labels[0],"interest"), 0)

    def test_visibility_filters_both_queues_and_never_adds_an_answer(self):
        self.assertIn("private.personality_effective_responses", sf.HISTORY)
        self.assertIn("h.recency=1 and not h.hidden", sf.HISTORY)
        self.assertIn("private.personality_claim_visibility", sf.REVIEWS)
        self.assertIn("not coalesce(v.hidden,false)", sf.REVIEWS)
        c, _ = packet()
        visible = database([response(c, "no", edited=True)], [review(1, "correct")])
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sf.write(folder/("roster"+sf.SUFFIX), {"p1":permission()})
            first = sf.rebuild(visible,folder)
            reports = folder/("testflight-claim-reviews"+sf.SUFFIX)
            before = sf.load(reports)
            self.assertTrue(before)
            hidden = sf.rebuild(database(),folder)
            self.assertEqual(sf.load(reports), {})
            self.assertEqual(hidden["coverage"]["claim_reviews"]["signals"], {})
            for task in hidden["tasks"].values():
                self.assertEqual(task["labels"],0)
            self.assertEqual(sf.rebuild(visible,folder), first)
            self.assertEqual(sf.load(reports), before)

    def test_personal_corrections_and_additions_are_separate_from_accuracy(self):
        rows = [review(1,"correct"), review(2,"add",source="U"),
                review(3,"correct",source="U"), review(4,"yes"), review(5,"no"),
                review(6,"neutral"), review(7,"reset"), review(8,"reset",source="U")]
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sf.write(folder/("roster"+sf.SUFFIX), {"p1":permission()})
            empty = sf.rebuild(database(),folder)
            result = sf.rebuild(database(reviews=rows*2),folder)
            self.assertEqual(result["sha256"],empty["sha256"])
            self.assertEqual(result["coverage"]["claim_reviews"],dict(
                signals=dict(correction=1, addition=3, yes=1, no=1, neutral=1),
                judged=2, confirmation_rate=0.5))
            path = folder/("testflight-claim-reviews"+sf.SUFFIX)
            personal = sf.load(path)["p1"]
            corrected = personal[rows[0][1]]
            self.assertEqual(corrected["source"],"self_report")
            self.assertEqual(corrected["edit_id"],str(rows[0][2]))
            self.assertEqual(corrected["original"],dict(receipt="d"*64,prediction_sha256="c"*64))
            added = personal[rows[2][1]]
            self.assertEqual((added["signal"],added["source"]),("addition","self_report"))
            self.assertNotIn("original",added)
            self.assertNotIn(rows[6][1],personal)
            self.assertEqual(path.stat().st_mode & 0o077,0)
            self.assertNotIn("e.label", sf.REVIEWS)
            self.assertNotIn("e.value", sf.REVIEWS)
            candidate = (folder/("testflight-candidate"+sf.SUFFIX)).read_text()
            for row in rows:
                self.assertNotIn(row[1], candidate)
                self.assertNotIn(str(row[2]), candidate)
            sf.write(folder/("roster"+sf.SUFFIX), {})
            sf.rebuild(database(reviews=rows),folder)
            self.assertEqual(sf.load(path),{})

    def test_unverified_or_mixed_records_cannot_become_reviews(self):
        r = review(1,"correct")
        for row in [review(1,"yes",owner=IMPORT),review(1,"no",revision="b"*64),
                    review(1,"no",source="U"),review(1,"hide"),review(1,"restore"),
                    (*r[:5],"forged",*r[6:]), (*r[:4],None,*r[5:])]:
            with self.assertRaises(ValueError):
                sf.claim_reviews(database(reviews=[row]),{"p1":permission()},"development")

    def test_disagreement_is_preserved_per_participant(self):
        second = dict(permission(),owner=IMPORT,inputs={"b"*64:permission()["inputs"][REV]})
        grants = {"p1":permission(),"p2":second}
        db = Mock()
        db.execute.side_effect = lambda query, params: [
            review(1, "yes" if params[0] == UUID(OWNER) else "no",
                   owner=str(params[0]),revision=params[1][0])]
        private, counts = sf.claim_reviews(db,grants,"development")
        claim = review(1,"yes")[1]
        self.assertEqual(private["p1"][claim]["signal"],"yes")
        self.assertEqual(private["p2"][claim]["signal"],"no")
        self.assertEqual(counts["judged"],2)
        second.update(split="evaluation",inputs=permission()["inputs"])
        with self.assertRaisesRegex(ValueError,"multiple participants"):
            sf.claim_reviews(db,grants,"development")

    def test_held_out_reviews_are_aggregate_only_and_do_not_enter_development(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            grant = dict(permission(),split="evaluation")
            sf.write(folder/("roster"+sf.SUFFIX), {"held-out":grant})
            row = review(1,"correct")
            db = database(reviews=[row])
            candidate = sf.rebuild(db,folder)
            db.execute.assert_not_called()
            result = sf.rebuild(db,folder,candidate["sha256"])
            self.assertEqual(result["coverage"]["claim_reviews"],dict(
                signals=dict(correction=1),judged=0,confirmation_rate=None))
            self.assertEqual(sf.load(folder/("testflight-claim-reviews"+sf.SUFFIX)), {})
            for private in ("held-out",OWNER,row[1],str(row[2])):
                self.assertNotIn(private,sr._json(result))
