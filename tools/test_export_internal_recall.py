"""Synthetic, offline operator export checks. No Supabase or model access."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from importlib.util import find_spec
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch
from uuid import UUID

import direct_claims
import personality_reply
import run_sol_analysis as sol
import export_internal_recall as export
import publish_personality_result as completion
from prepare_internal_recall import _personality, prepare, stage_image
from written_ontology import sol_recall as recall
from written_ontology.sol_recall import source_index

OWNER = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
AT = "2025-02-03T04:05:06Z"
PHOTO = "a"*32 + ".jpg"


def encoded(obj):
    return json.dumps(obj, sort_keys=True).encode()


class Fake:
    def __init__(self):
        self.calls = []
        self.enrolled = True
        self.marker = dict(schema="written-internal-import-v1", purpose="private_profile_evaluation",
                           build="76", owner_id=OWNER)
        self.grant = dict(schema="written-internal-recall-v1", purpose="private_profile_evaluation",
                          model="gpt-6.2-sol", owner_id=OWNER, issued_at=AT, active=True,
                          allowed_sources=["steam", "photos"])
        self.links = [dict(user_id=OWNER, source="steam", connected_at=AT, record_count=1)]
        self.rows = [dict(user_id=OWNER, source="steam", data_type="owned_game",
                          item_id="synthetic-test-id", name="Pottery studio", extra={})]
        self.manifest = dict(visibility="visible-only-v1", photos=[dict(kind="screenshot", file=PHOTO, created=AT)],
                             photos_still_to_upload=0)
        self.image = b""
        self.after = lambda: None

    def collaborator(self, owner):
        assert owner == UUID(OWNER)
        self.calls.append("collaborator")
        return self.enrolled

    def image_names(self, owner):
        assert owner == UUID(OWNER)
        return {PHOTO}

    def current_x_pages(self, owner):
        assert owner == UUID(OWNER)
        return []

    def has_choice(self, owner):
        assert owner == UUID(OWNER)
        return self.grant is not None

    def superseded_preset(self, owner):
        assert owner == UUID(OWNER)
        return getattr(self, "preset_version", None)

    def storage(self, owner, name):
        assert owner == UUID(OWNER)
        self.calls.append(name)
        if name == "recall-consent.json":
            return encoded(self.grant)
        if name == "internal-import.json":
            return encoded(self.marker)
        if name == "manifest.json":
            return encoded(self.manifest)
        assert name == PHOTO
        return self.image

    def connections(self, owner, selected):
        assert owner == UUID(OWNER)
        self.calls.append("connections")
        return deepcopy(self.links)

    def records(self, owner, source, kinds):
        assert owner == UUID(OWNER)
        self.calls.append("records")
        rows = deepcopy(self.rows)
        self.after()
        return rows


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.scratch = TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.out = self.base / "fresh"
        self.remote = Fake()

    def run_export(self, source="steam"):
        export.run(self.remote, owner_id=OWNER, sources=[source], output=self.out)

    def reject(self, source="steam"):
        with self.assertRaises((ValueError, KeyError, OSError)):
            self.run_export(source)
        self.assertEqual(list(self.base.iterdir()), [])

    def use_photos(self):
        self.remote.links[0]["source"] = "photos"
        self.remote.rows.clear()
        from PIL import Image
        stream = BytesIO()
        Image.new("RGB", (16, 16), (38, 127, 242)).save(stream, "JPEG")
        self.remote.image = stream.getvalue()

    def stage(self, source):
        key = self.base / "key"
        key.write_bytes(os.urandom(32))
        options = (dict(photos=self.out/"photos", photo_receipt=self.out/"photo-receipt.json")
                   if source == "photos" else {})
        prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                key=key, sources=[source], output=self.base/"packets", **options)
        return json.loads((self.base/"packets"/"evidence.json").read_bytes())

    def test_connected_build_76_import_without_settings(self):
        self.remote.grant = None
        self.run_export()
        self.assertEqual(self.remote.calls.count("internal-import.json"), 2)
        self.assertNotIn("recall-consent.json", self.remote.calls)
        self.assertEqual(self.stage("steam")[0]["source"], "steam")
        export.run(self.remote, owner_id=OWNER, sources=["steam"], recheck=self.out)
        self.remote.links.clear()
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, sources=["steam"], recheck=self.out)

    def test_first_party_regroup_rechecks_all_records_despite_newer_build(self):
        self.remote.grant = None
        export.run(self.remote, owner_id=OWNER, output=self.out)
        archived = (self.out/"consent.json").read_bytes()
        self.remote.marker["build"] = str(int(self.remote.marker["build"])+1)
        args = dict(owner_id=OWNER, recheck=self.out)
        with self.assertRaises(export.Refused):
            export.run(self.remote, **args)
        export.run(self.remote, **args, memory_regroup=True)
        self.remote.rows[0]["name"] += " changed"
        with self.assertRaisesRegex(export.Refused, "Source records changed"):
            export.run(self.remote, **args, memory_regroup=True)
        self.assertEqual(archived, (self.out/"consent.json").read_bytes())

    def test_regroup_rejects_downgrade_wrong_owner_or_new_permissions(self):
        self.remote.grant = None
        self.remote.marker["build"] = "99"
        export.run(self.remote, owner_id=OWNER, output=self.out)
        original = self.remote.marker.copy()
        for changes in (dict(build="98"),dict(build="100",purpose="another"),
                        dict(build="100",owner_id=OTHER),dict(build="unknown"),
                        dict(build="100",active=True)):
            self.remote.marker = dict(original,**changes)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                export.run(self.remote, owner_id=OWNER, recheck=self.out, memory_regroup=True)
        self.remote.marker = dict(original,build="100")
        self.remote.links[0]["record_count"] += 1
        with self.assertRaisesRegex(ValueError, "connections changed"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out, memory_regroup=True)
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, output=self.base/"new", memory_regroup=True)

    def personality(self, provider=None, *, upgraded=False):
        entries = [
            ["e01", "s01", "g01", "2024", "did", "I visited the pottery workshop."],
            ["e03", "s02", "g01", "2025-01", "said", "I liked the pottery workshop."],
            ["e04", "m01", None, None, "plan", "I might go back next year."],
            ["e05", None, "g02", "2025-02-01", "chat", "Compared two glazes."],
            ["e06", "s02", None, None, "draft", "An invitation to make a 茶碗."],
        ]
        row = dict(source="chatgpt", data_type="personality_v4", item_id="current",
                   detail="\n".join(json.dumps(r, ensure_ascii=False) for r in entries),
                   extra=dict(import_id="1632800d-fbee-4344-b7ac-382564e12345", prompt="secret prompt"))
        if provider is not None:
            row["extra"]["provider"] = provider
        self.automatic([row, dict(row, item_id="old", detail="prior answer"),
                        dict(row, data_type="personality_result", detail="old result"),
                        dict(row, data_type="reference", detail="answer key")])
        self.remote.marker["build"] = "77"
        if upgraded:
            self.remote.grant = dict(Fake().grant, build="75", allowed_sources=sorted(export.LEGACY_SOURCES))
            self.remote.preset_version = "earlier-full-preset"
        export.run(self.remote, owner_id=OWNER, output=self.out)
        return row, self.stage("chatgpt")

    def test_personality_blind_scope_and_grouping(self):
        row, cards = self.personality()
        self.assertEqual([c["action"] for c in cards], ["did", "said", "plan", "chat", "draft"])
        self.assertEqual([c["date"] for c in cards], ["2024", "2025-01", None, "2025-02-01", None])
        self.assertEqual(cards[0]["event"], cards[1]["event"])
        self.assertNotEqual(cards[1]["event"], cards[3]["event"])
        self.assertIsNone(cards[2]["event"])
        packet = json.dumps(direct_claims.investigation(cards).payload, ensure_ascii=False)
        self.assertIn("茶碗", packet)
        for private in (OWNER, row["extra"]["import_id"], "secret prompt", "old result",
                        "prior answer", "answer key", '"e01"', '"s01"', '"g01"'):
            self.assertNotIn(private, packet)
        row["detail"] += "changed"
        with self.assertRaises(export.Refused):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_personality_requires_the_internal_scope_and_well_formed_evidence(self):
        self.reject("chatgpt")  # original source decision retains precedence
        self.automatic([dict(source="chatgpt", data_type="personality_v4", item_id="current",
                             detail='["e03","s01","g01","2025-02-29","did","Test"]',
                             extra=dict(import_id=OTHER))])
        self.remote.marker["build"] = "86"
        export.run(self.remote, owner_id=OWNER, output=self.out)
        with self.assertRaises(ValueError):
            self.stage("chatgpt")

    def test_writing_guide_is_private_and_does_not_change_sol_evidence(self):
        report = "## 1. Portrait\nYou have kept a sketchbook for years.\n## 2. Observations\n1. They draw boats."
        guide = ("## 3. My everyday writing voice\n**Voice basis:** casual chats\n"
                 "Voice notes — Short questions in Chinese.\nReaction — 比我想像中好！\nInvitation — 下次一起？")
        body, notes = personality_reply.split_voice(report + "\n\n" + guide)
        self.assertEqual(body, report)
        self.assertEqual(notes, personality_reply.WritingGuide(
            "casual chats", "Short questions in Chinese.", "比我想像中好！", "下次一起？"))
        self.assertEqual(personality_reply.split_voice(report), (report, None))
        for provider in ("chatgpt", "claude", "gemini", "muse"):
            def project(content):
                row = dict(provider=provider, extra=dict(import_id=OTHER, provider=provider, format="ai_report_v1"),
                           detail=json.dumps(["e01", None, None, None, "ai_report", content]))
                return list(_personality(row, b"synthetic"))
            baseline = project(report)
            self.assertEqual(project(report + " " + " ".join(guide.split())), baseline)
            for variant in (guide, guide.replace("casual chats", "personal messages"),
                            guide.split("\n", 1)[1], guide.replace("\n", "\r\n"),
                            "3) My everyday writing voice\nVoice basis — insufficient",
                            guide + "\nReaction — I went surfing.",
                            "## 3. My everyday writing voice\nI love completely fictional places."):
                self.assertEqual(project(report + "\n\n" + variant), baseline)
            with self.assertRaisesRegex(ValueError, "Missing Personality report"):
                project(guide)
            with self.assertRaises(personality_reply.EchoedPrompt):
                direct_claims.investigation([dict(baseline[0], context=" ".join((report+" "+guide).split()))])

    def test_sparse_or_damaged_voice_never_becomes_a_guide(self):
        report = "A portrait\nYou enjoy painting."
        complete = ("\n### 3. My everyday writing voice\nVoice basis — personal messages\n"
                    "Voice notes — Short English sentences.\nReaction — Fun!\nInvitation — Come too?")
        self.assertEqual(personality_reply.split_voice(report + complete)[1].basis, "personal messages")
        for broken in (complete.replace("personal messages", "insufficient"),
                       complete.replace("personal messages", "professional emails"),
                       complete.split("Invitation")[0], complete + "\nReaction — Duplicate",
                       complete + "x"*400):
            self.assertEqual(personality_reply.split_voice(report + broken), (report, None))

    def test_private_excerpts_stay_out_of_evidence_even_without_voice(self):
        report = "## 1. Portrait\nYou keep a sketchbook.\n## 2. Observations\n1. They draw boats."
        voice = ("## 3. My everyday writing voice\nVoice basis — casual chats\n"
                 "Voice notes — Plain English.\nReaction — Fun!\nInvitation — Come too?")
        words = ("Original words — Is the lighthouse supposed to have legs\n"
                 "Original words — I may have drawn a flamingo\nSetup — My first sketch\n"
                 "Private context — A drawing exercise in a chat.")
        moment = "Moment 1 — funny\n" + words
        excerpts = "## 4. In my own words\n" + moment
        def project(content):
            row = dict(provider="chatgpt", extra=dict(import_id=OTHER, provider="chatgpt", format="ai_report_v1"),
                       detail=json.dumps(["e01", None, None, None, "ai_report", content]))
            return list(_personality(row, b"synthetic"))
        baseline = project(report)
        self.assertTrue(baseline)
        _, expected_guide = personality_reply.split_voice(report + "\n" + voice)
        self.assertEqual(personality_reply.split_voice(report + "\n" + voice + "\n" + excerpts),
                         (report, expected_guide))
        for suffix in (excerpts, "Voice basis — insufficient\n" + excerpts,
                       "### In my own words\nA confidential aside.", "4) In my own words\nNo eligible excerpts",
                       moment, words, "**Original words:** A drawing exercise.", "Private context — A chat."):
            with self.subTest(suffix=suffix):
                self.assertEqual(project(report + "\n" + suffix), baseline)
                self.assertEqual(personality_reply.split_voice(report + "\n" + suffix), (report, None))
                with self.assertRaisesRegex(ValueError, "Missing Personality report"):
                    project(suffix)
        self.assertEqual(project(report + " " + " ".join(excerpts.split())), baseline)
        with self.assertRaises(personality_reply.EchoedPrompt):
            personality_reply.check_prepared([dict(baseline[0], context=" ".join((report + " " + excerpts).split()))])
        ordinary = report + "\n2. They like describing the moment they finish a drawing in my own words."
        self.assertEqual(personality_reply.split_voice(ordinary), (ordinary, None))

    def test_personality_ai_report_is_one_unverified_interpretation(self):
        report = ("\r\n# Profile of Morgan Example\r\n\r\nYou may enjoy quiet studios.\n"
                  "You might like 茶碗.\nhttps://example.test morgan@example.test")
        detail = json.dumps(["e01", None, None, None, "ai_report", report])
        self.automatic([dict(source="chatgpt", data_type="personality_v4", item_id="current",
                             detail=detail, extra=dict(import_id=OTHER, provider="claude", format="ai_report_v1"))])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        cards = self.stage("chatgpt")
        self.assertEqual(len(cards), 1)
        card = cards[0]
        self.assertEqual(card["source"], "claude")
        self.assertEqual(card["action"], "Unverified AI interpretation")
        self.assertIsNone(card["event"])
        self.assertIsNone(card["date"])
        self.assertEqual(card["context"], "You may enjoy quiet studios. You might like 茶碗.")
        packet, = sol._rows(cards)
        self.assertEqual(packet, [1, "claude", card["action"], None, card["context"], None])
        proof = json.loads((self.base/"packets/proof.json").read_bytes())
        self.assertEqual(proof["chatgpt_detail_sha256"], sha256(detail.encode()).hexdigest())

    def test_optional_hometown_reaches_sol_only_as_unverified_context(self):
        for provider in ("chatgpt", "claude", "gemini", "muse"):
            for hometown in ("", "Hometown: 仙台市", "Hometown: [Sendai | JP | stated]",
                             "Hometown: [São João del-Rei | BR | educated guess]"):
                with self.subTest(provider=provider, hometown=hometown):
                    report = ("## 1. Portrait\nYou collect prints.\n" + hometown +
                              "\n## 2. Things a friend knows\n1. You draw birds.\n"
                              "## 3. My everyday writing voice\nVoice basis — insufficient")
                    row = dict(provider=provider, extra=dict(import_id=OTHER, provider=provider, format="ai_report_v1"),
                               detail=json.dumps(["e01", None, None, None, "ai_report", report]))
                    item, = _personality(row, b"synthetic")
                    expected = " ".join(filter(None, ["You collect prints.", hometown,
                                                     "## 2. Things a friend knows 1. You draw birds."]))
                    packet, = sol._rows([item])
                    self.assertEqual(packet, [1, provider, "Unverified AI interpretation", None, expected, None])

    def test_smart_quoted_v4_paste_uses_normal_observation_validation(self):
        def project(body):
            detail = json.dumps(["e01", None, None, None, "ai_report", "AI report\n" + body])
            row = dict(provider="chatgpt", detail=detail,
                       extra=dict(import_id=OTHER, provider="chatgpt", format="ai_report_v1"))
            return list(_personality(row, b"synthetic"))

        one = '[“e01”,“s01”,“g01”,“2024-02-29”,“did”,“Visited “Studio A”, then left.”]'
        two = '[“e02”,“s02”,null,null,“plan”,“Return in spring.”]'
        first, second = project(one + "\n" + two)
        self.assertEqual(first["context"], "Visited “Studio A”, then left.")
        self.assertEqual((first["date"], second["action"]), ("2024-02-29", "plan"))
        self.assertEqual(project("A report\n" + one)[0]["action"], "Unverified AI interpretation")
        for malformed in (one + "\n" + one, one.replace("2024", "2025"),
                          two.replace("plan", "other"), two[:-1] + ',“extra”]'):
            with self.assertRaises(ValueError):
                project(malformed)

    def test_legacy_or_current_prompt_is_never_a_provider_reply(self):
        legacy = ("Extract evidence about me for a private personal profile.\nSynthetic instructions. "
                  "Omit personality labels, confidence scores, interpretations and summaries.")
        current = ("What have you come to understand about me across our conversations? "
                   "Give the portrait without citations, evidence tables, confidence scores or JSON.")
        answer = "You once made a boat.\nYou keep drawings from that project."
        def project(provider, content):
            row = dict(provider=provider, extra=dict(import_id=OTHER, provider=provider, format="ai_report_v1"),
                       detail=json.dumps(["e01", None, None, None, "ai_report", "AI report\n"+content]))
            return list(_personality(row, b"synthetic"))
        for provider in ("chatgpt", "claude", "gemini", "muse"):
            for value in (legacy, current.upper(), legacy+"\n"+current, current[:120],
                          "> You said:\r\n**"+legacy+"**\n\nChatGPT said:"):
                with self.assertRaisesRegex(ValueError, "paste the assistant"):
                    project(provider, value)
                with self.assertRaisesRegex(ValueError, "paste the assistant"):
                    direct_claims.investigation([dict(source=provider, action="Unverified AI interpretation",
                                                       context=value)])
            self.assertEqual(project(provider, legacy+"\n"+current+"\nAssistant:\n"+answer),
                             project(provider, answer))
            self.assertEqual(project(provider, legacy+"\n# Personal report for [Name]\n"+answer),
                             project(provider, answer))
            structured = json.dumps(["e01", "s02", "g01", None, "did", "I made a boat."])
            item, = project(provider, current+"\n```jsonl\n"+structured+"\n```")
            self.assertEqual((item["context"], item["action"]), ("I made a boat.", "did"))
            self.assertIn(legacy.splitlines()[0], project(provider, answer+"\nYou asked: "+legacy)[0]["context"])

    def test_personality_ai_report_requires_exact_envelope_and_body(self):
        fields = ["e01", None, None, None, "ai_report", "A profile\nPerhaps interested in gardening."]
        detail = json.dumps(fields)
        metadata = dict(import_id=OTHER, provider="chatgpt", format="ai_report_v1")
        ordinary = json.dumps(["e02", "s02", None, None, "said", "I collect seeds."])
        invalid = [
            (dict(import_id=OTHER, provider="chatgpt"), detail),
            (dict(metadata, format="other"), detail),
            (dict(import_id=OTHER, format="ai_report_v1"), detail),
            (metadata, ordinary),
            (metadata, detail + "\n" + ordinary),
            (metadata, detail + "\n" + detail),
        ]
        for i, value in [(0, "e02"), (1, "s01"), (2, "g01"), (3, "2024"), (4, "said"),
                         (5, None), (5, "Title only"), (5, "Title\n  "), (5, "Title\n\0text"),
                         (5, "Title\nhttps://example.test")]:
            invalid.append((metadata, json.dumps(fields[:i] + [value] + fields[i+1:])))
        for index, (extra, payload) in enumerate(invalid):
            with self.subTest(index=index):
                self.out = self.base / f"invalid-report-{index}"
                self.automatic([dict(source="chatgpt", data_type="personality_v4", item_id="current",
                                     detail=payload, extra=extra)])
                export.run(self.remote, owner_id=OWNER, output=self.out)
                with self.assertRaises(ValueError):
                    self.stage("chatgpt")

    def test_personality_excludes_prior_results_and_inactive_or_empty_evidence(self):
        row = dict(source="chatgpt", data_type="personality_v4", item_id="current",
                   detail="[]", extra=dict(import_id=OTHER))
        self.automatic([row, dict(row, data_type="personality_result", detail="Old report")])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        with self.assertRaises(ValueError):
            self.stage("chatgpt")
        row["excluded"] = True
        fresh = self.base/"filtered"
        export.run(self.remote, owner_id=OWNER, output=fresh)
        self.assertEqual(json.loads((fresh/"snapshot.json").read_bytes())["records"], [])

    def test_personality_completion_requires_final_review_owner_and_current_import(self):
        self.verify_personality_completion(None)  # legacy ChatGPT

    def test_claude_personality_completion(self):
        self.verify_personality_completion("claude")

    def test_gemini_personality_completion(self):
        self.verify_personality_completion("gemini")

    def test_muse_personality_completion(self):
        self.verify_personality_completion("muse")

    def test_upgraded_personality_completion_binds_prior_version(self):
        self.verify_personality_completion("chatgpt", upgraded=True)
        export.run(self.remote, owner_id=OWNER, recheck=self.out)
        self.remote.preset_version = "changed-decision"
        with self.assertRaises(export.Refused):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)
        self.remote.grant["active"] = False
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_unknown_personality_provider_cannot_relabel_evidence(self):
        with self.assertRaisesRegex(ValueError, "Unknown Personality provider"):
            self.personality("steam")

    def direct_screen(self, run):
        index = recall.source_index(run)
        observed = recall.save_observations(run, index, {}, recall.scans(run, index))
        self.assertEqual(observed, index)
        job = direct_claims.investigation(list(recall.investigable(observed).values()))
        raw = dict(findings=[dict(target="interest_concept", name="Pottery", original="", parent="",
                                   evidence=[dict(role="targeted",ids=[1,2])], reason="Enjoyed the workshop.")])
        result = sol._validate(job,raw)
        direct_claims.bind(job,result,dict(request=sol._request_key(job)[0],
                                           response_sha256=sha256(sol._json(raw).encode()).hexdigest()))
        pool,citations = recall.stage_review(run, observed, result)
        direct_claims.save(run,pool,citations,dict(zip(pool,result["items"],strict=True)))
        self.assertFalse(list((run/"text").glob("*.json")))

    def test_valid_owner_signature_cannot_downgrade_the_reader(self):
        import hmac
        self.personality("chatgpt")
        run, key = self.base/"packets", self.base/"key"
        proof = recall.load(run/"proof.json")
        proof.pop("chatgpt_binding")
        scoped = hmac.digest(key.read_bytes(),UUID(OWNER).bytes,"sha256")
        for value in ("direct-evidence-v1","global-investigation-v1",None):
            if value is None:
                proof.pop("review_mode")
            else:
                proof["review_mode"] = value
            binding = hmac.new(scoped,completion._json(proof).encode(),sha256).hexdigest()
            path = run/"proof.json"
            path.chmod(0o600)
            path.write_bytes(encoded(dict(proof,chatgpt_binding=binding)))
            with self.assertRaisesRegex(ValueError,"current direct evidence"):
                completion.verified_proof(run,OWNER,key)

    def test_seal_rejects_old_or_absent_direct_decisions_even_if_files_are_rehashed(self):
        self.personality("chatgpt")
        run = self.base/"packets"
        self.direct_screen(run)
        screen = run/"screen"
        marker = screen/"verified.json"
        marker.chmod(0o600)
        marker.write_bytes(encoded(dict(recall.load(marker),mode="direct-evidence-v1")))
        with self.assertRaisesRegex(ValueError,"changed card verification"):
            recall.seal(run,self.base/"sealed")
        path = screen/"eligibility.json"
        path.chmod(0o600)
        original = recall.load(path)
        key, item = next(iter(original.items()))
        for entries in ({}, {key:dict(item,origin="direct-evidence-v1")},
                        {key:dict(item,decisions=[])}, {key:dict(item,evidence_sha256="a"*64)}):
            path.write_bytes(encoded(entries))
            marker.write_bytes(encoded(recall._verification_marker(run)))
            with self.assertRaisesRegex(ValueError,"eligibility"):
                recall.check_verification(run)
            with self.assertRaisesRegex(ValueError,"eligibility"):
                recall.seal(run,self.base/"sealed")
            with self.assertRaisesRegex(ValueError,"eligibility"):
                recall.finish_verification(run)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            recall.seal(run,self.base/"sealed")
        path.write_bytes(encoded(original))
        questions = screen/"questions.json"
        self.assertFalse(questions.exists())
        questions.write_bytes(encoded({"legacy":"old"}))
        with self.assertRaisesRegex(ValueError,"legacy"):
            recall.finish_verification(run)
        questions.unlink()
        (run/"editor").mkdir()
        with self.assertRaisesRegex(ValueError,"legacy"):
            recall.finish_verification(run)
        self.assertFalse((self.base/"sealed").exists())

    def test_invalid_frozen_report_never_crosses_publication_boundary(self):
        self.personality("chatgpt")
        run, out = self.base/"packets", self.base/"sealed"
        self.direct_screen(run)
        recall.seal(run,out)
        report, freeze = recall.load(out/"predictions.json"), recall.load(out/"freeze.json")
        key, item = next(iter(report["eligibility"].items()))
        def replace(name, contents):
            path = out/name
            path.chmod(0o600)
            path.write_bytes(encoded(contents))
        for change in (dict(review_mode="direct-evidence-v1"), dict(review_mode="global-investigation-v1"),
                       dict(investigation=dict(request="c"*64, response="d"*64)), dict(questions=[{}]),
                       dict(eligibility={}), dict(eligibility=None),
                       dict(eligibility={key:dict(item,origin="legacy")})):
            altered = dict(report, **change)
            if change.get("eligibility",True) is None:
                del altered["eligibility"]
            replace("predictions.json",altered)
            replace("freeze.json",dict(freeze,prediction_sha256=recall.sha(out/"predictions.json")))
            with patch.object(recall,"seal"), self.assertRaises(ValueError):
                completion.verified_receipt(run=run,output=out,owner_id=OWNER,key=self.base/"key")

    def verify_personality_completion(self, provider, *, upgraded=False):
        row, cards = self.personality(provider, upgraded=upgraded)
        expected = provider or "chatgpt"
        run = self.base/"packets"
        proof = json.loads((run/"proof.json").read_bytes())
        prior_version = "earlier-full-preset" if upgraded else None
        self.assertEqual(proof.get("superseded_preset_version"), prior_version)
        self.assertEqual(proof["sources"], [expected])
        self.assertEqual(proof["cards_by_source"], {expected: 5})
        self.assertEqual(proof["records_by_source"], {expected: 1})
        self.assertEqual({card["source"] for card in cards}, {expected})
        self.assertEqual(cards[0]["event"], cards[1]["event"])
        self.assertEqual({r[1] for r in direct_claims.investigation(cards).payload["evidence"]}, {expected})
        self.assertFalse((run/"text").exists())
        conn = MagicMock()
        publish = dict(run=run, key=self.base/"key", output=self.base/"sealed")
        def publish_verified(**kwargs):
            completion._publish(conn,*completion.verified_receipt(**kwargs))
        with self.assertRaises(ValueError):
            publish_verified(owner_id=OTHER, **publish)
        with self.assertRaisesRegex(ValueError,"Missing or changed card verification"):
            publish_verified(owner_id=OWNER, **publish)
        conn.execute.assert_not_called()
        self.direct_screen(run)
        conn.execute.return_value.fetchall.return_value = [("chatgpt", None), ("steam", AT)]
        with self.assertRaises(ValueError):
            publish_verified(owner_id=OWNER, **dict(publish, output=self.base/"older"))
        conn.execute.return_value.fetchall.return_value = [("chatgpt", None)]
        body_digest = sha256(row["detail"].encode()).hexdigest()
        conn.execute.return_value.fetchone.return_value = (dict(row["extra"], import_id=OTHER), body_digest)
        with self.assertRaises(ValueError):
            publish_verified(owner_id=OWNER, **publish)
        different_provider = "chatgpt" if expected != "chatgpt" else "claude"
        conn.execute.return_value.fetchone.return_value = (
            dict(row["extra"], provider=different_provider), body_digest)
        with self.assertRaisesRegex(ValueError, "superseded"):
            publish_verified(owner_id=OWNER, **dict(publish, output=self.base/"switched"))
        self.assertNotIn("insert into", str(conn.execute.call_args_list))
        conn.execute.return_value.fetchone.return_value = (row["extra"], body_digest)
        publish["output"] = self.base/"confirmed"
        publish_verified(owner_id=OWNER, **publish)
        check, credentials = conn.execute.call_args_list[-2].args
        self.assertIn("is not distinct from", check)
        self.assertEqual(credentials, (UUID(OWNER), prior_version))
        query, values = conn.execute.call_args.args
        self.assertIn("'personality_result'", query)
        result = publish["output"]/"predictions.json"
        claim = json.loads(result.read_bytes())["claims"][0]
        self.assertEqual(claim["event_count"], 1)
        self.assertEqual(set(claim["sources"]), {expected})
        self.assertEqual(values, (UUID(OWNER), row["extra"]["import_id"], recall.sha(result), expected))

    def automatic(self, rows, *extra):
        self.remote.grant = None
        sources = sorted({r["source"] for r in rows} | set(extra))
        self.remote.links = [dict(user_id=OWNER, source=s, connected_at=AT,
                                  record_count=sum(r["source"] == s for r in rows)) for s in sources]
        self.remote.records = lambda owner, source, kinds: [
            dict(user_id=OWNER, item_id=str(i), extra={}) | r
            for i, r in enumerate(rows) if r["source"] == source and r["data_type"] in kinds]

    def test_automatic_sources_and_missing_coverage_are_distinct(self):
        self.automatic([
            dict(source="apple_calendar", data_type="event", name="Studio class",
                 extra=dict(start=AT, cal_type="local")),
            dict(source="petsmart", data_type="pet", name="Private pet name", creator="Cat",
                 detail="Cat · Bengal", extra=dict(birthday="hidden", weight="hidden")),
            dict(source="chewy", data_type="pet", name="Private pet name", detail="Bengal"),
            dict(source="location", data_type="place", name="Private street", extra=dict(
                city="Test city", country="Test country", district="hidden", latitude="hidden")),
            dict(source="apple_music", data_type="apple_music_subscription", name="subscribed"),
            dict(source="youtube", data_type="subscription", name="新工房"),
            dict(source="google_calendar", data_type="event", name="Undated studio booking"),
            dict(source="user", data_type="profile", name="hidden")],
            "twitter", "apple_podcasts", "unknown_source", "steam")
        next(r for r in self.remote.links if r["source"] == "steam")["synthetic"] = True
        routes = export.run(self.remote, owner_id=OWNER, output=self.out)
        self.assertEqual(routes["steam"]["route"], "inactive or excluded")
        self.assertEqual(routes["unknown_source"]["route"], "no private model adapter")
        self.assertNotIn("user", routes)
        for source in ("youtube", "google_calendar", "twitter"):
            self.assertEqual(routes[source]["route"], "model")
            self.assertIn(source, (self.out/"snapshot.json").read_text())
        key = self.base/"key"
        key.write_bytes(os.urandom(32))
        proof = prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                        key=key, output=self.base/"packets")
        self.assertEqual(proof["cards_by_source"], dict(apple_calendar=1, apple_music=0, apple_podcasts=0,
                                                        chewy=1, location=1, petsmart=1,
                                                        google_calendar=1, youtube=1, twitter=0))
        proof["cards_by_source"]["location"] = 0
        proof_path = self.base/"packets"/"proof.json"
        proof_path.chmod(0o600)
        proof_path.write_bytes(encoded(proof))
        with self.assertRaises(ValueError):
            source_index(self.base/"packets")
        evidence = (self.base/"packets"/"evidence.json").read_text()
        for token in ("Private", "hidden", "subscribed", "Ordered"):
            self.assertNotIn(token, evidence)
        for token in ("Saved pet profile", "Bengal", "Test city", "Studio class"):
            self.assertIn(token, evidence)
        export.run(self.remote, owner_id=OWNER, recheck=self.out)
        self.remote.links.append(dict(user_id=OWNER, source="netflix", connected_at=AT))
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_private_health_keeps_actions_dates_and_hourly_coverage(self):
        def activity(kind, name, **extra):
            return dict(source="health", data_type=kind, name=name, extra=extra, collected_at=AT)

        day = activity("activity_day", "2025-01-29", steps=0, exercise_min=14,
                       active_kcal=85, first_move="08:00")
        workout = dict(activity("workout", "Rowing", duration_min=42, distance_km="6.20",
                                energy_kcal=340, started_at="2025-01-30T01:25:00Z"),
                       detail="2025-01-29", item_id=OTHER)
        hours = [activity("activity_hour", f"{h:02}:00", hour=h, steps=h*10, share=f"{h / 276:.4f}")
                 for h in reversed(range(24))]
        rows = [
            day, workout, activity("workout", "Cycling", duration_min=35), *hours,
            activity("age", "hidden", birth_year="hidden"),
            activity("biological_sex", "never uploaded"),
            activity("diagnosis", "never uploaded"),
            dict(day, synthetic=True, name="2025-01-01"),
            activity("workout", "Excluded", excluded=True),
            dict(workout, removed_at=AT, name="Removed"),
        ]
        self.automatic(rows)
        routes = export.run(self.remote, owner_id=OWNER, output=self.out)
        self.assertEqual(routes["health"]["route"], "model")
        self.assertNotIn("never uploaded", (self.out/"snapshot.json").read_text())
        cards = self.stage("health")
        root = self.base/"packets"
        proof = json.loads((root/"proof.json").read_bytes())
        self.assertEqual(proof["records_by_source"], {"health": 28})
        self.assertEqual(proof["health_records_by_type"],
                         dict(activity_day=1, workout=2, activity_hour=24, age=1))
        self.assertEqual(proof["cards_by_source"], {"health": 4})
        self.assertEqual(len({c["event"] for c in cards}), 4)
        day_card, row, bike, profile = cards
        self.assertEqual((day_card["action"], day_card["date"]), ("Recorded day", "2025-01-29"))
        for token in ("steps=0", "exercise_min=14", "active_kcal=85", "first_move=08:00"):
            self.assertIn(token, day_card["context"])
        self.assertEqual((row["action"], row["date"]), ("Logged workout", "2025-01-29"))
        for token in ("Rowing", "2025-01-30T01:25:00Z", "duration_min=42", "distance_km=6.20", "energy_kcal=340"):
            self.assertIn(token, row["context"])
        self.assertIsNone(bike["date"])  # collected_at is never an activity date
        self.assertIsNone(profile["date"])
        self.assertEqual(profile["context"].count("steps="), 24)
        self.assertTrue(profile["context"].startswith("00:00 steps=0"))
        self.assertIn("23:00 steps=230", profile["context"])
        motion = direct_claims.investigation(cards).payload["evidence"]
        self.assertEqual(len(motion), 4)
        for token in (OWNER, OTHER, "hidden", "Excluded", "Removed", "2025-01-01", "never uploaded"):
            self.assertNotIn(token, str(motion))
        index = source_index(root)
        self.assertEqual(recall.investigable(recall.observe(index, {}, {})), {c["id"]: c for c in cards})
        self.assertFalse(list((root/"text").glob("*.json")))

    def test_health_no_activity_means_unknown(self):
        self.automatic([dict(source="health", data_type="age", name="hidden"),
                        dict(source="health", data_type="activity_day", name="2025-01-01"),
                        dict(source="steam", data_type="owned_game", name="Pottery studio")])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        key = self.base/"key"
        key.write_bytes(os.urandom(32))
        proof = prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                        key=key, output=self.base/"packets")
        self.assertEqual(proof["records_by_source"]["health"], 2)
        self.assertEqual(proof["cards_by_source"], {"health": 0, "steam": 1})

    def test_health_changes_invalidate_run_even_with_same_connection(self):
        day = dict(source="health", data_type="activity_day", name="2025-01-01",
                   extra=dict(steps="47"))
        self.automatic([day])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        export.run(self.remote, owner_id=OWNER, recheck=self.out)
        day["extra"]["steps"] = "98"
        with self.assertRaisesRegex(export.Refused, "Source records changed"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)
        day["extra"]["steps"] = "47"
        day["excluded"] = True
        with self.assertRaisesRegex(export.Refused, "Source records changed"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_automatic_preserves_previous_source_decision(self):
        self.remote.links.append(dict(user_id=OWNER, source="petsmart", connected_at=AT))
        routes = export.run(self.remote, owner_id=OWNER, output=self.out)
        self.assertEqual(routes["petsmart"]["route"], "outside saved source decision")
        self.assertNotIn("petsmart", (self.out/"snapshot.json").read_text())
        self.assertEqual(export.live_observations(self.remote, owner_id=OWNER, key=b"k"*32), [])
        self.remote.grant["active"] = False
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_connected_sources_enter_discovery_and_group_mirrors(self):
        now = datetime.now(timezone.utc)
        latest = (now - timedelta(minutes=10)).isoformat()
        prior = (now - timedelta(days=31)).isoformat()
        google_event = dict(source="google_calendar", data_type="event", name="Pottery lesson",
                            extra={"start": AT, "calendar": "Studio"})
        mirror = dict(google_event, source="apple_calendar", extra={"start": AT, "account": "Gmail"})
        sub = dict(source="youtube", data_type="subscription", collected_at=latest, name="Studio channel")
        self.automatic([google_event, mirror, sub, dict(sub, collected_at=prior, name="expired"),
                        dict(sub, name="removed", extra={"is_synthetic": True}),
                        dict(google_event, name="hidden", extra={"start": AT, "calendar": "void"}),
                        dict(source="google_calendar", data_type="calendar", name="void", excluded=True),
                        dict(sub, data_type="liked_video", name="Glazing", extra={"published_at": AT})],
                       "twitter")
        page = dict(user_id=OWNER, captured_at=latest, endpoint="likes",
                    items=[dict(id="73", text="One subject"), dict(id="74", text="hidden", protected=True)])
        pages = [page, dict(page, endpoint="bookmarks")]
        self.remote.current_x_pages = MagicMock(return_value=pages)
        args = dict(owner_id=OWNER, key=b"k"*32)
        cards = export.live_observations(self.remote, **args)
        self.assertEqual({c["action"] for c in cards},
                         {"Scheduled entry", "Subscribed", "Liked video", "likes", "bookmarks"})
        self.assertEqual(len(cards), 6)
        self.assertEqual(len({c["event"] for c in cards if c["source"].endswith("_calendar")}), 1)
        self.assertEqual(len({c["event"] for c in cards if c["source"] == "twitter"}), 1)
        self.assertTrue(all(c["date"] is None for c in cards if not c["source"].endswith("_calendar")))
        for omitted in ("expired", "removed", "hidden", OWNER):
            self.assertNotIn(omitted, str(cards))
        self.assertEqual(list(self.base.iterdir()), [])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        key = self.base/"key"
        key.write_bytes(os.urandom(32))
        proof = prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                        key=key, output=self.base/"packets")
        idx = source_index(self.base/"packets")
        self.assertEqual(proof["cards_by_source"], dict(apple_calendar=1, google_calendar=1, youtube=2, twitter=2))
        self.assertEqual({c["action"] for c in idx.values()}, {c["action"] for c in cards})
        self.assertEqual(len({c["event"] for c in idx.values() if c["source"].endswith("_calendar")}), 1)
        for omitted in ("expired", "removed", "hidden", OWNER):
            self.assertNotIn(omitted, str(idx))
        rows = direct_claims.investigation(list(idx.values())).payload["evidence"]
        self.assertIn("Glazing", str([r for r in rows if r[1]=="youtube"]))
        self.assertIn("One subject", str([r for r in rows if r[1]=="twitter"]))
        self.remote.current_x_pages = MagicMock(return_value=[])
        with self.assertRaisesRegex(ValueError, "X archive changed"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)
        self.remote.current_x_pages = MagicMock(side_effect=[pages, []])
        with self.assertRaises(ValueError):
            export.live_observations(self.remote, **args)

    def test_retained_x_is_current_by_connection_and_content_not_age(self):
        self.automatic([], "twitter")
        self.remote.links[0]["last_distilled_at"] = AT
        page = dict(user_id=OWNER, run_id=OTHER, captured_at=AT, endpoint="following",
                    items=[dict(id="73", name="Old studio"), dict(id="74", name="Removed", excluded=True)])
        self.remote.current_x_pages = MagicMock(return_value=[page])
        cards = export.live_observations(self.remote, owner_id=OWNER, key=b"k"*32)
        self.assertEqual(len(cards), 1)
        export.run(self.remote, owner_id=OWNER, output=self.out)
        card, = self.stage("twitter")
        self.assertIn("Old studio", card["context"])
        self.assertNotIn("Removed", card["context"])
        export.run(self.remote, owner_id=OWNER, recheck=self.out)
        page["items"].clear()
        with self.assertRaisesRegex(export.Refused, "X archive changed"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)
        page["captured_at"] = "2025-03-01T00:00:00Z"
        with self.assertRaisesRegex(export.Refused, "current connection"):
            export.run(self.remote, owner_id=OWNER, recheck=self.out)

    def test_full_build_75_requires_later_submission_and_matching_import(self):
        self.remote.grant.update(build="75", allowed_sources=sorted(export.LEGACY_SOURCES))
        self.reject("chatgpt")
        self.remote.preset_version = "old"
        self.remote.marker["owner_id"] = OTHER
        self.reject("chatgpt")
        self.remote.marker["owner_id"] = OWNER
        self.remote.grant["active"] = False
        self.reject("chatgpt")
        self.remote.grant.update(active=True, allowed_sources=["steam"])
        self.reject("chatgpt")
        self.assertNotIn("records", self.remote.calls)

    def test_disconnected_or_excluded_personality_never_supersedes_preset(self):
        client = object.__new__(export.Supabase)
        row = dict(version="first", report=dict(import_id=OTHER),
                   connection=dict(user_id=OWNER, source="chatgpt"))
        client.query = MagicMock(return_value=[])
        self.assertIsNone(client.superseded_preset(UUID(OWNER)))
        client.query.return_value = [row]
        self.assertEqual(client.superseded_preset(UUID(OWNER)), "first")
        row["report"]["synthetic"] = True
        self.assertIsNone(client.superseded_preset(UUID(OWNER)))
        row["report"].pop("synthetic")
        row["connection"]["excluded"] = True
        self.assertIsNone(client.superseded_preset(UUID(OWNER)))

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_all_connected_picks_up_images_and_albums_without_manual_flags(self):
        self.use_photos()
        self.automatic([dict(source="photos", data_type="album", name="Craft fair", extra={"count": 5}),
                        dict(source="photos", data_type="album", name="private@example.com"),
                        dict(source="photos", data_type="photo_summary", name="Library", extra={"analysed": 1})])
        export.run(self.remote, owner_id=OWNER, output=self.out)
        key = self.base/"key"
        key.write_bytes(os.urandom(32))
        proof = prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                        key=key, output=self.base/"packets")
        self.assertEqual(proof["cards_by_source"], {"photos": 3})
        cards = (self.base/"packets"/"evidence.json").read_text()
        self.assertIn("Craft fair", cards)
        self.assertIn("Screenshot", cards)
        self.assertNotIn("private@", cards)

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_connected_build_76_photo_import(self):
        self.remote.grant = None
        self.use_photos()
        self.run_export("photos")
        self.assertEqual(self.stage("photos")[0]["action"], "Screenshot")

    def test_import_record_must_match_build_owner_purpose_and_file(self):
        for changes in (dict(build="75"), dict(owner_id=OTHER), dict(purpose="unrelated"),
                        dict(active=True), dict(schema="written-internal-recall-v1")):
            self.remote = Fake()
            self.remote.grant = None
            self.remote.marker.update(changes)
            self.reject()
            self.assertNotIn("connections", self.remote.calls)
        self.remote = Fake()
        self.remote.grant = self.remote.marker
        self.reject()
        self.assertNotIn("records", self.remote.calls)

    def test_legacy_decision_or_error_never_falls_back_to_import(self):
        for changes in (dict(active=False), dict(allowed_sources=["photos"]), dict(schema="bad")):
            self.remote = Fake()
            self.remote.grant.update(changes)
            self.reject()
            self.assertNotIn("internal-import.json", self.remote.calls)
        self.remote = Fake()
        self.remote.has_choice = MagicMock(side_effect=OSError("offline"))
        self.reject()
        self.assertNotIn("internal-import.json", self.remote.calls)

    def test_new_decision_during_import_invalidates_export(self):
        stopped = dict(self.remote.grant, active=False)
        self.remote.grant = None
        self.remote.after = lambda: setattr(self.remote, "grant", stopped)
        self.reject()

    def test_selected_active_summaries_feed_real_preparer(self):
        for flags in ({"synthetic": True}, {"excluded": True}, {"markedRemoved": True}):
            self.remote.rows.append(dict(self.remote.rows[0], name="withheld", extra=flags))
        self.run_export()
        self.assertNotIn("manifest.json", self.remote.calls)
        self.assertEqual(self.remote.calls.count("collaborator"), 2)
        self.assertEqual(self.remote.calls.count("recall-consent.json"), 2)
        self.assertEqual(self.remote.calls.count("connections"), 2)
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.out/"snapshot.json").stat().st_mode & 0o777, 0o600)
        self.assertNotIn(b"withheld", (self.out/"snapshot.json").read_bytes())
        cards = self.stage("steam")
        self.assertEqual(len(cards), 1)
        self.assertIn("Pottery studio", cards[0]["context"])

    def test_null_summary_metadata_keeps_source_date_distinct_from_import(self):
        source = "prime_video"
        self.remote.grant["allowed_sources"] = [source]
        self.remote.links[0].update(source=source, connected_at="2025-02-03T04:05:06+00:00",
                                    last_distilled_at=None)
        self.remote.rows[0].update(source=source, data_type="viewing", detail="2024-05-01",
                                   extra=None, collected_at=AT, distilled_at=AT)
        self.remote.rows.append(dict(self.remote.rows[0], item_id="second", detail=""))
        self.run_export(source)
        rows = json.loads((self.out/"snapshot.json").read_bytes())["records"]
        self.assertEqual([r["extra"] for r in rows], [{}, {}])
        self.assertEqual(rows[0]["collected_at"], AT)
        self.assertEqual({c["date"] for c in self.stage(source)}, {"2024-05-01", None})

    def test_malformed_summary_metadata_is_not_treated_as_null(self):
        for extra in ("", "{}", [], ["ignored"], False, 0):
            with self.subTest(extra=extra):
                self.remote.rows[0]["extra"] = extra
                self.reject()

    def test_unapproved_sources_cannot_be_requested(self):
        for source in ("spotify", "user"):
            self.reject(source)
        self.assertFalse(self.remote.calls)
        for source in ("youtube", "google_calendar", "twitter", "health"):
            self.reject(source)  # older receipt does not authorize these connections
        self.assertNotIn("records", self.remote.calls)

    def test_internal_context_survives_keywords_and_keeps_source_boundaries(self):
        stamp = datetime.now(timezone.utc).isoformat()
        base = dict(source="google_calendar", data_type="event", name="Private pottery workshop",
                    extra=dict(start=AT, calendar="Evenings", notes="Personalized gifts class",
                               sensitivity="private", location="Studio"))
        self.automatic([
            base, dict(base, source="apple_calendar", extra=dict(base["extra"], account="Gmail")),
            dict(base, name="Cancelled class", extra=dict(start=AT, cancelled=True)),
            dict(base, name="No start", extra={"notes":"Workshop proposed"}),
            dict(base, name="Withdrawn event", extra=dict(start=AT, calendar="withdrawn")),
            dict(source="google_calendar", data_type="calendar", name="withdrawn", removed_at=AT),
            dict(source="amazon", data_type="purchased_product", name="Personalized " + "c" * 1100,
                 detail="Illustrated edition", extra=dict(ordered=AT, asin="ASINTEST", order="private-ref")),
            dict(source="youtube", data_type="playlist_item", name="工房", creator="Art studio",
                 collected_at=stamp, extra={"added_at":AT,"video_id":"art"}),
            dict(source="youtube", data_type="liked_video", name="工房", creator="Art studio",
                 collected_at=stamp, extra={"video_id":"art","published_at":AT}),
            dict(source="youtube", data_type="playlist", name="Glaze recipes", collected_at=stamp),
        ], "twitter")
        self.remote.current_x_pages = lambda owner: [
            dict(user_id=OWNER, captured_at=stamp, endpoint=kind, items=[dict(
                id="78", text="kiln firing", name="Ceramic craft", created_at=AT)])
            for kind in ("following","likes","bookmarks","authored")]
        export.run(self.remote, owner_id=OWNER, output=self.out)
        key = self.base/"test-key"
        key.write_bytes(os.urandom(32))
        proof = prepare(owner_id=OWNER, snapshot=self.out/"snapshot.json", consent=self.out/"consent.json",
                        key=key, output=self.base/"packets")
        self.assertEqual(proof["cards_by_source"], dict(apple_calendar=1, google_calendar=3, youtube=3,
                                                        amazon=1, twitter=4))
        idx = source_index(self.base/"packets")
        for term in ("ASINTEST", "Illustrated edition", "c"*1100, "Personalized gifts class",
                     "Cancelled entry", "Undated calendar entry", "工房", "Glaze recipes", "kiln firing"):
            self.assertIn(term, str(idx))
        for omitted in (OWNER, "private-ref", "Withdrawn event"):
            self.assertNotIn(omitted, str(idx))
        by_action = {c["action"]:c for c in idx.values()}
        self.assertEqual(by_action["Playlist addition"]["event"], by_action["Liked video"]["event"])
        self.assertIsNone(by_action["Liked video"]["date"])
        self.assertIsNone(by_action["bookmarks"]["date"])
        self.assertEqual(by_action["authored"]["date"], AT[:10])
        self.assertNotEqual(by_action["authored"]["event"], by_action["following"]["event"])
        self.assertEqual(by_action["likes"]["event"], by_action["bookmarks"]["event"])
        self.assertEqual(recall.investigable(recall.observe(idx, {}, {})), idx)
        self.assertEqual({c["source"] for c in idx.values()}, set(proof["cards_by_source"]))
        self.assertFalse(list((self.base/"packets"/"text").glob("*.json")))
        self.assertEqual(len({r["event"] for r in idx.values() if "Private pottery" in r["context"]}), 1)

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_full_photo_review_ocr_and_missing_object(self):
        self.remote.grant = None
        self.use_photos()
        self.remote.manifest = dict(visibility="visible-only-v1", photos=[
            dict(file=PHOTO, kind="captured", created=AT, venue="Test Art Centre", venue_distance_m=12,
                 nearby=["Station"], neighbourhood="Arts District", favourite=True, caption="Previous guess"),
            dict(file="b"*32+".jpg", kind="screenshot", created=AT)], photos_still_to_upload=1)
        self.run_export("photos")
        def recognize(folder, staged):
            self.assertEqual(len(staged), 1)
            return {staged[0]["file"]:["窯", "Workshop Café"]}
        with patch("prepare_internal_recall._scan_images", recognize):
            self.stage("photos")
        folder = self.base/"packets"
        info = json.loads((folder/"proof.json").read_bytes())["image_review"]
        self.assertEqual(info, dict(uploaded=1, missing=1, ocr_scanned=1))
        index = source_index(folder)
        packet = json.loads((folder/"vision"/"sheet-01.json").read_bytes())
        self.assertEqual(packet[0][1]["ocr"], ["窯", "Workshop Café"])
        self.assertEqual(packet[0][1]["metadata"]["venue_distance_m"], 12)
        self.assertIn("Arts District", str(packet))
        self.assertNotIn("Previous guess", str(packet))
        self.assertEqual((folder/"vision"/"images"/"P0001.jpg").read_bytes(), self.remote.image)
        self.assertFalse((folder/"vision"/"sheet-01.jpg").exists())
        scans = recall.scans(folder, index)
        self.assertEqual(set(scans), {"P0001"})
        with self.assertRaises(ValueError):
            recall.observe(index, {}, scans)
        notes = {"P0001":dict(model="gpt-6-luna", request="a"*64, response="b"*64,
                              observation="Workshop sign")}
        observed = recall.observe(index, notes, scans)
        self.assertEqual(observed["P0001"]["context"], "Workshop sign")
        self.assertEqual(observed["P0001"]["scan"]["ocr"], ["窯", "Workshop Café"])

    def test_consent_is_validated_before_any_summaries(self):
        for changes in (dict(schema="old"), dict(owner_id=OTHER), dict(active=1), dict(active=False),
                        dict(allowed_sources=["photos"]), dict(allowed_sources="steam"),
                        dict(allowed_sources=["steam", "steam"]), dict(allowed_sources=["steam", "youtube"]),
                        dict(model="other"), dict(purpose="publication"), dict(issued_at="2099-01-01T00:00:00Z"),
                        dict(issued_at="2024-01-01T00:00:00"), dict(issued_at="2024-01-01T00:00:00+08:00")):
            with self.subTest(changes=changes):
                self.remote = Fake()
                self.remote.grant.update(changes)
                self.reject()
                self.assertNotIn("connections", self.remote.calls)
                self.assertNotIn("records", self.remote.calls)

    def test_current_membership_and_connection_required(self):
        self.remote.enrolled = False
        self.reject()
        self.assertEqual(self.remote.calls, ["collaborator"])
        for links in ([], self.remote.links * 2, [dict(self.remote.links[0], user_id=OTHER)],
                      [dict(self.remote.links[0], synthetic=True)], [dict(self.remote.links[0], excluded=True)]):
            self.remote = Fake()
            self.remote.links = links
            self.reject()
            self.assertNotIn("records", self.remote.calls)

    def test_wrong_summary_owner_or_source_refused(self):
        for change in (dict(user_id=OTHER), dict(source="spotify"), dict(data_type="profile")):
            self.remote = Fake()
            self.remote.rows[0].update(change)
            self.reject()

    def test_excluded_parent_calendar_veto_survives_filtering(self):
        src = "apple_calendar"
        event = dict(user_id=OWNER, source=src, data_type="event", name="Ceramics workshop",
                     item_id="event", extra=dict(calendar="fictional", cal_type="local", start=AT))
        parent = dict(user_id=OWNER, source=src, data_type="calendar", name="fictional", item_id="parent")
        for flags in (dict(origin="synthetic"), dict(markedRemoved="1"), dict(provider="google")):
            self.remote.rows = [event, dict(parent, extra=flags)]
            self.assertFalse(export._summaries(self.remote, UUID(OWNER), src, internal=False))

    def test_changes_abort_and_cleanup_only_this_stage(self):
        for change in (lambda: setattr(self.remote, "enrolled", False),
                       lambda: self.remote.grant.update(active=False),
                       lambda: self.remote.grant.update(build="new"),
                       lambda: self.remote.links[0].update(record_count=2)):
            self.remote = Fake()
            self.remote.after = change
            self.reject()
        self.out.mkdir()
        (self.out/"valuable").write_bytes(b"keep")
        with self.assertRaises(ValueError):
            self.run_export()
        self.assertEqual((self.out/"valuable").read_bytes(), b"keep")

    def test_recheck_validates_authorization_without_refetching_summaries(self):
        self.run_export()
        self.remote.calls.clear()
        export.run(self.remote, owner_id=OWNER, sources=["steam"], recheck=self.out)
        self.assertNotIn("records", self.remote.calls)
        self.remote.grant["active"] = False
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, sources=["steam"], recheck=self.out)
        self.assertTrue((self.out/"snapshot.json").is_file())

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_export_and_stage_select_only_jpeg_and_preserve_verified_bytes(self):
        from PIL import Image
        self.use_photos()
        original = self.remote.image
        folder = self.base/"jpg"
        row = dict(kind="captured", file=PHOTO, created=AT)
        png = BytesIO()
        Image.new("RGB", (16, 16)).save(png, "PNG")
        for data in (png.getvalue(), b"invalid", original[:-8]):
            with self.subTest(length=len(data)), patch.object(Image, "open", wraps=Image.open) as opened:
                self.remote.image = data
                with self.assertRaisesRegex(export.Refused, "Expected a reduced-size JPEG"):
                    self.run_export("photos")
                self.assertFalse(self.out.exists())
                self.assertEqual(opened.call_args.kwargs["formats"], ("JPEG",))
                opened.reset_mock()
                folder.mkdir(exist_ok=True)
                with self.assertRaisesRegex(ValueError, "Expected a reduced-size JPEG"):
                    stage_image(self.base, 1, row, data, b"x"*32, internal=True, occurrences={})
                self.assertEqual(opened.call_args.kwargs["formats"], ("JPEG",))
                self.assertEqual(list(folder.iterdir()), [])
        card, item = stage_image(self.base, 1, row, original, b"x"*32, internal=True, occurrences={})
        self.assertEqual((folder/item["file"]).read_bytes(), original)
        self.assertEqual(card["image_sha256"], sha256(original).hexdigest())
        self.assertNotIn("upload_sha256", card)

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_verified_jpeg_export_and_preparation(self):
        self.use_photos()
        self.remote.manifest.pop("visibility")  # Legacy, explicitly scoped manual consent.
        self.run_export("photos")
        receipt = json.loads((self.out/"photo-receipt.json").read_bytes())
        self.assertEqual(receipt["files"], {PHOTO: sha256(self.remote.image).hexdigest()})
        self.assertEqual(receipt["manifest_sha256"], sha256(encoded(self.remote.manifest)).hexdigest())
        self.assertEqual(self.stage("photos")[0]["action"], "Screenshot")
        self.remote.manifest["photos"][0]["kind"] = "saved"
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, sources=["photos"], recheck=self.out)

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_internal_recheck_refuses_unmarked_or_mismatched_photo_receipts(self):
        self.remote.grant = None
        self.use_photos()
        self.remote.manifest.pop("visibility")
        self.reject("photos")
        self.assertNotIn(PHOTO, self.remote.calls)
        self.remote.manifest["visibility"] = "visible-only-v1"
        self.run_export("photos")
        path = self.out/"photo-receipt.json"
        receipt = json.loads(path.read_bytes())
        for changed in (dict(receipt, files={}), dict(receipt, manifest_sha256="bad")):
            path.write_bytes(encoded(changed))
            with self.assertRaisesRegex(export.Refused, "Photo receipt"):
                export.run(self.remote, owner_id=OWNER, sources=["photos"], recheck=self.out)

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_bad_missing_or_unfinished_photos_fail_closed(self):
        self.use_photos()
        for change in (dict(file="../x.jpg"), dict(kind="other"), dict(owner_id=OTHER),
                       dict(excluded=True), dict(sha256="bad")):
            self.remote.manifest["photos"] = [dict(dict(kind="screenshot", file=PHOTO), **change)]
            self.reject("photos")
        self.use_photos()
        entry = dict(kind="screenshot", file=PHOTO)
        self.remote.manifest["photos"] = [entry, entry]
        self.reject("photos")
        self.remote.manifest["photos"] = [entry]
        self.remote.manifest["photos_still_to_upload"] = 1
        self.reject("photos")
        self.remote.manifest["photos_still_to_upload"] = 0
        self.remote.image = b"invalid"
        self.reject("photos")

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_new_decision_blocks_any_further_photo_read(self):
        self.use_photos()
        self.run_export("photos")
        self.remote.grant["active"] = False
        self.remote.calls.clear()
        with self.assertRaises(ValueError):
            export.run(self.remote, owner_id=OWNER, sources=["photos"], recheck=self.out)
        self.assertEqual(self.remote.calls, ["collaborator", "recall-consent.json"])

    @unittest.skipUnless(find_spec("PIL"), "Install owner-images")
    def test_manifest_change_and_interrupted_download_remove_only_private_stage(self):
        self.use_photos()
        get = self.remote.storage
        def changed(owner, name):
            if name == PHOTO:
                self.remote.manifest["changed"] = True
            return get(owner, name)
        self.remote.storage = changed
        self.reject("photos")
        def interrupted(owner, name):
            if name == PHOTO:
                raise OSError("unavailable")
            return get(owner, name)
        self.remote.storage = interrupted
        self.reject("photos")

    def test_authenticated_owner_path_and_read_only_database(self):
        settings = dict(SUPABASE_URL="https://fixture.supabase.co", SUPABASE_SECRET_KEY="fixture",
                        WRITTEN_DATABASE_URL="unused")
        with patch.dict(os.environ, settings, clear=True), patch.object(export, "build_opener") as opener:
            client = export.Supabase()
            response = opener.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"{}"
            with patch.object(client, "query", return_value=[OWNER]):
                client.storage(UUID(OWNER), "recall-consent.json")
            with patch.object(client, "query", return_value=[f"{OWNER}/{OTHER}"]), self.assertRaises(export.Refused):
                client.storage(UUID(OWNER), "internal-import.json")
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(req.full_url.split("?")[0],
                             f"{settings['SUPABASE_URL']}/storage/v1/object/authenticated/library-photos/{OWNER}/recall-consent.json")
            self.assertEqual(req.get_header("Apikey"), "fixture")
            self.assertIsNone(export.NoRedirect().redirect_request())
            driver = MagicMock()
            conn = driver.connect.return_value.__enter__.return_value
            conn.info.host = "db.fixture.supabase.co"
            conn.execute.return_value = [(True,)]
            with patch.dict("sys.modules", {"psycopg": driver}):
                self.assertTrue(client.collaborator(UUID(OWNER)))
                self.assertIs(conn.read_only, True)
                conn.execute.assert_any_call("set local time zone 'UTC'")
                self.assertIn("private.profile_test_eligible", conn.execute.call_args.args[0])
                self.assertEqual(conn.execute.call_args.args[1], (UUID(OWNER),))
                self.assertTrue(client.has_choice(UUID(OWNER)))
                self.assertEqual(conn.execute.call_args.args[1], (f"{OWNER}/recall-consent.json",))
                conn.execute.return_value = [(False,)]
                self.assertFalse(client.has_choice(UUID(OWNER)))
                conn.execute.return_value = []
                with self.assertRaises(export.Refused):
                    client.has_choice(UUID(OWNER))
                conn.info.host = "db.other.supabase.co"
                with self.assertRaises(export.Refused):
                    client.collaborator(UUID(OWNER))

    def test_failures_never_print_credentials_or_response_details(self):
        with (patch.object(export, "Supabase", side_effect=RuntimeError("do not print this")),
              patch("sys.argv", ["export", "--owner-id", OWNER, "--source", "steam", "--output", str(self.out)]),
              patch("sys.stderr", new_callable=StringIO) as err, self.assertRaises(SystemExit)):
            export.main()
        self.assertNotIn("do not print this", err.getvalue())


if __name__ == "__main__":
    unittest.main()
