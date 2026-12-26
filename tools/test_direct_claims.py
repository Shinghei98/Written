"""An evidence-bound global investigation on synthetic data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import card_delivery
import direct_claims
import incremental_sol
import run_sol_analysis as sol
import sol_wire as wire
from test_direct_pooling import direct, select
from test_live_card_policy import report


class DirectReaders(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.cards = report("Rowing class", "Reserve boat")["evidence"]
        self.job = direct_claims.investigation(self.cards)
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("offline only")))

    def test_only_global_investigator_receives_the_handbook(self):
        handbook = (Path(__file__).resolve().parents[1]/"docs"/"WRITTEN-ONTOLOGY.md").read_text(
            encoding="utf-8"
        ).strip()
        prompt, _ = wire.request(self.job)
        instructions, data = prompt.split(wire.MARKER)
        self.assertEqual(instructions.count(handbook), 1)
        self.assertEqual(data, sol._json(self.job.payload))
        job = sol.Job("vision", [], [], sol.VISION, (self.root/"photo.jpg",))
        self.assertNotIn(handbook, job.prompt())

    def test_handbook_changes_invalidate_global_request(self):
        original = sol._request_key(self.job)[0]
        handbook = self.root/"handbook.md"
        with patch.object(direct_claims, "_HANDBOOK", handbook):
            handbook.write_text("Synthetic term definitions.", encoding="utf-8")
            self.assertNotEqual(sol._request_key(self.job)[0], original)
            handbook.write_text("", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Missing ontology handbook"):
                self.job.prompt()

    def test_one_read_over_old_panel_size_no_second_request_or_added_support(self):
        session = incremental_sol.Session(self.root, b"fictional secret"*2, ontology=sol.DIRECT)
        raw = dict(findings=[direct("activity", "rowing", 1)[1] for _ in range(8)])
        with patch.object(sol, "_run_codex", return_value=wire.encode(self.job, raw)) as transport:
            first = session.read(self.job, self.root, None)
            self.assertEqual(len(first["items"]), 8)
            self.assertEqual(set(transport.call_args.args[1]["properties"]), {"terms"})
            self.assertEqual(session.read(self.job, self.root, None), first)
            self.assertEqual(transport.call_count, 1)
            self.assertFalse(hasattr(session, "on_review"))
            self.assertFalse(hasattr(card_delivery, "preview"))

    def test_bare_object_and_pursuit_share_one_correction_target(self):
        for unit, thing, pursuit in (("instrument","cello","playing cello"),
                                     ("language","Italian","learning Italian"),
                                     ("collecting","stamps","collecting stamps")):
            result = select(report(thing, pursuit), direct(unit, thing, 1), direct("activity", pursuit, 2))
            card, = result["questions"]
            self.assertEqual(card["subject"], pursuit)
            self.assertEqual(card["evidence_ids"], ["e1", "e2"])
            self.assertEqual(result["outcomes"], {"c1":"ask", "c2":"ask"})

    def test_name_cannot_validate_itself_or_block_an_unrelated_subject(self):
        result = select(report("Rowing class", "Unrelated"), direct("activity", "rowing", 1),
                        direct("creator", "Unknown Author", 2), direct("book", "未確認", 2))
        self.assertEqual([q["subject"] for q in result["questions"]], ["rowing"])

    def test_music_people_and_groups_have_no_card_target(self):
        from jsonschema import Draft202012Validator
        from test_composition_contract import finding
        forms = Draft202012Validator(self.job.schema)
        for target in ("solo", "group", "creator", "interest_group", "interest_person"):
            row = dict(finding(target, "North Star", 1), target=target)
            self.assertFalse(forms.is_valid({"findings": [row]}))
        for target in ("creator", "interest_person", "interest_group"):
            for domain in ("", "Music", "unknown domain"):
                result = sol._validate(self.job, {"findings": [
                    finding(target, "North Star", 1, parent=domain),
                    finding("activity", "rowing", 2),
                ]})
                with self.subTest(target=target, domain=domain):
                    self.assertEqual([i["slot"] for i in result["items"]], [2])
                    self.assertEqual(sum(result["rejected"].values()), 1)

    def test_supported_memories_share_global_evidence_without_changing_the_deck(self):
        from test_composition_contract import bound, finding, packet, reviewed_packet
        from test_live_card_policy import policy
        from claim_review import inventory
        facts = [dict(c, source="apple_music", action="Saved track", context=t)
                 for c,t in zip(self.cards, ("Golden · Mira Rye", "Violet · Mira Rye"))]
        facts += [dict(self.cards[0], id="watch", source="prime", action="Watched",
                       context="North Tower", event="screening"),
                  dict(self.cards[1], id="hobby", context="built a model", event="model")]
        ordinary = (finding("screen", "North Tower", 3, role="diagnostic", original="North Tower"),
                    finding("activity", "building models", 4))
        baseline, _ = packet(facts, *ordinary)
        extra = (finding("memory_person", "Mira Rye", 1, 2, parent="Music", original="Mira Rye"),
                 finding("memory_screen", "North Tower", 3, role="diagnostic", original="North Tower"))
        job, result = bound(facts, *extra, *ordinary)
        self.assertEqual(result["rejected"], {"duplicate-memory": 1})
        data, items = reviewed_packet(job, result)
        self.assertEqual([i["target"] for i in items], ["screen", "activity", "memory_person"])
        self.assertEqual(items[-1]["claim"]["confidence"], "supported")
        self.assertEqual(items[-1]["claim"]["ids"], ["e1", "e2"])
        with patch.object(sol, "_codex", side_effect=AssertionError("sealed projection only")):
            before = policy.select(baseline, owner="fixture")
            after = policy.select(data, owner="fixture")
            self.assertEqual([q["subject"] for q in after["questions"]],
                             [q["subject"] for q in before["questions"]])
            self.assertEqual(after["outcomes"]["c3"], "internal")
            fingerprint = direct_claims._digest(data)
            view = dict(after, prediction_sha256=fingerprint, excluded_evidence_ids=[])
            memories, _, _ = inventory(data, fingerprint, [], review=view)
            artist, = [c for c in memories if c["label"] == "Mira Rye"]
            self.assertEqual((artist["kind"], artist["confidence"]), ("interest", "supported"))
            self.assertEqual(len(artist["evidence"]), 2)

    def test_supplementary_confidence_needs_action_attributable_to_the_named_target(self):
        from test_composition_contract import bound, finding
        base = self.cards[0]
        for source, action, context, target, parent in [
            ("twitter", "following", "Mira Rye", "memory_person", "Business & finance"),
            ("youtube", "Subscribed", "Mira Rye · popular creator", "memory_person", "Digital media"),
            ("apple_music", "Saved track", "Mira Rye · Motion", "memory_group", "Music"),
            ("apple_music", "Explicit like", "Mira Rye soundtrack", "memory_screen", ""),
            ("spotify", "Saved track", "Mira Rye soundtrack", "memory_work", ""),
            ("chatgpt", "Unverified AI interpretation", "You love Mira Rye.", "memory_work", ""),
            ("chatgpt", "said", "My favorite show is North Tower.", "memory_work", "")]:
            facts = [dict(base, source=source, action=action, context=context)]
            with self.subTest(source=source, action=action):
                _, result = bound(facts, finding(target, "Mira Rye", 1, role="diagnostic", parent=parent))
                self.assertEqual(result["rejected"], {"insufficient-memory-support": 1})
                self.assertEqual(result["claims"], [])
        facts = [dict(base, source="chatgpt", action="said", context="Mira Rye is my favorite artist.")]
        _, result = bound(facts, finding("memory_person", "Mira Rye", 1, role="diagnostic", parent="Music"))
        self.assertEqual(result["claims"][0]["confidence"], "supported")

    def test_supplementary_reading_can_contribute_additional_citations(self):
        from test_composition_contract import bound, finding
        facts = [dict(c, source="chatgpt", action="said", context="I finished North Tower.")
                 for c in self.cards]
        _, result = bound(facts, finding("screen", "North Tower", 1, role="diagnostic"),
                          finding("memory_screen", "North Tower", 2, role="diagnostic"))
        self.assertEqual(result["rejected"], {})
        self.assertEqual([c["ids"] for c in result["claims"]], [[facts[0]["id"]], [facts[1]["id"]]])

    def test_nested_term_scopes_actions_and_their_evidence_from_transport_to_memories(self):
        from claim_review import project
        from test_composition_contract import reviewed_packet
        from written_ontology.v1 import memory_terms
        facts = [dict(c, source="chatgpt", action="said", context=text) for c, text in zip(self.cards, (
            "I watched Morning Tide in the Glass Roads series.", "I read Glass Roads."))]
        job = direct_claims.investigation(facts)
        term = dict(n=["Glass Roads"], c=[
            dict(t="screen", s=["Watched opening", "", "", "Morning Tide"], r=[["diagnostic", 1]]),
            dict(t="book", s=["Read the book"], r=[["diagnostic", 2]])])
        raw = wire.decode(job, {"terms": [term]})
        self.assertEqual(wire.encode(job, raw), {"terms": [term]})
        def project_report(job):
            result = sol._validate(job, raw)
            self.assertFalse(result["rejected"])
            direct_claims.bind(job, result, dict(request="1"*64, response_sha256="2"*64))
            data, _ = reviewed_packet(job, result)
            grouped = memory_terms.entries(project(data, "3"*64, ())[0])
            return data, grouped
        data, (entry,) = project_report(job)
        sealed, = memory_terms.report_index(data["claims"], data["eligibility"])
        self.assertEqual(sealed, dict(term_id=entry["term_id"], term_label="Glass Roads", claim_ids=["c1", "c2"]))
        self.assertEqual([(c["term_action"], c["label"], c["evidence"][0]["context"]) for c in entry["claims"]],
                         [("watched", "Morning Tide", facts[0]["context"]), ("read", "Glass Roads", facts[1]["context"])])
        self.assertTrue(all(len(c["evidence"]) == 1 for c in entry["claims"]))
        facts[0] = dict(facts[0], context="I watched Morning Tide.")
        _, independent = project_report(direct_claims.investigation(facts))
        self.assertEqual([t["term_label"] for t in independent], ["Morning Tide", "Glass Roads"])

    def test_transport_keeps_a_place_and_work_with_the_same_name_distinct(self):
        from test_composition_contract import finding
        raw = {"findings": [finding("city", "Silver Sound", 1), finding("screen", "Silver Sound", 2)]}
        encoded = wire.encode(self.job, raw)
        self.assertEqual(len(encoded["terms"]), 2)
        self.assertEqual(wire.decode(self.job, encoded), raw)

    def test_public_creator_and_show_keep_distinct_supported_propositions(self):
        from test_composition_contract import bound, finding
        facts = [dict(self.cards[0], source="youtube", action="Subscribed", context="雨社"),
                 dict(self.cards[1], source="youtube", action="Liked video", context="雨社 · The garden"),
                 dict(self.cards[0], id="said", source="chatgpt", action="said",
                      context="I finished North Tower and loved it.")]
        _, result = bound(facts,
            finding("memory_group", "Rain House", 1, 2, parent="Digital media", original="雨社"),
            finding("memory_work", "North Tower", 3, role="diagnostic"),
            finding("memory_screen", "North Tower", 3, role="diagnostic"))
        self.assertEqual([c["label"] for c in result["claims"]], ["Rain House (雨社)", "North Tower", "North Tower"])
        self.assertEqual([c["kind"] for c in result["claims"]], ["interest", "interest", "experience"])
        self.assertTrue(all(i["entry"]["decisions"][0]["memory_only"] for i in result["items"]))

    def test_composer_credit_links_actions_without_adding_a_vote(self):
        from test_composition_contract import bound, finding
        from test_music_catalogue import song
        composer = "Avery Finch"
        records = []
        for n, title in enumerate(("Estuary", "Overlook"), 1):
            track = dict(title=title, artist="Rowan Trio", album="Harbours")
            provider = dict(isrc=f"GBABC240000{n}", catalog_id=str(1700000000 + n))
            liked = dict(song(n, title=title), music=track, **provider)
            library = dict(liked, id=f"library{n}", source="music_library", action="Library track",
                           music=dict(track, composer=composer))
            # Device copies sometimes carry provider IDs only on their sealed Apple mirror.
            library.pop("isrc")
            library.pop("catalog_id")
            library["mirror"] = dict(liked, action="Library track")
            library["mirror"].pop("isrc" if n == 1 else "catalog_id")
            records.extend((liked, library))
        _, out = bound(records, finding("memory_person", composer, 1, 3, parent="Music"))
        item, = out["items"]
        self.assertEqual(item["claim"]["confidence"], "supported")
        self.assertEqual(item["roles"], {"m1":"targeted", "m2":"targeted",
                                         "library1":"context", "library2":"context"})
        self.assertCountEqual(item["claim"]["ids"], item["roles"])

        same = dict(records[0], id="playlist", action="Playlist item")
        _, out = bound([*records[:2], same], finding("memory_person", composer, 1, 3, parent="Music"))
        self.assertEqual(out["rejected"], {"insufficient-memory-support": 1})

    def test_ambiguous_or_unlinked_catalogue_credits_do_not_support_a_person(self):
        from test_composition_contract import bound, finding
        from test_music_catalogue import song
        composer = "Avery Finch"
        fields = dict(title="Estuary", album="Finch: Pieces", artist="Rowan Trio")
        first = dict(song(1, title="Overlook"), music=dict(fields, title="Overlook", composer=composer))
        liked = dict(song(2, title="Estuary"), music=fields, isrc="GBABC2400123", catalog_id="1700000123")
        donor = dict(liked, id="holder", source="music_library", action="Library track",
                     music=dict(fields, composer=composer))
        other_credit = dict(donor, id="other", music=dict(fields, composer="Lane Snow"))
        cases = {
            "two different composer credits": [donor, other_credit],
            "same catalog ID but competing ISRC": [dict(donor, isrc="GBABC2400456")],
            "same ISRC but competing catalog ID": [dict(donor, catalog_id="1700000456")],
            "no common recording ID": [{k:v for k,v in donor.items() if k not in {"isrc","catalog_id"}}],
            "surname only on the album": [dict(donor, music=fields)],
            "named only as a performer on a different recording":
                [dict(donor, music=dict(fields, artist=composer))],
        }
        proposed = finding("memory_person", composer, 1, 2, parent="Music")
        for condition, witnesses in cases.items():
            with self.subTest(condition=condition):
                _, out = bound([first, liked, *witnesses], proposed)
                self.assertEqual(out["rejected"], {"insufficient-memory-support": 1})

    def test_music_subject_is_evidence_only_even_when_an_unrelated_role_is_cited(self):
        from test_composition_contract import finding, packet
        from test_live_card_policy import policy
        from test_music_catalogue import song
        for field, who, target in (("artist", "Rain Owls", "interest_group"),
                                   ("composer", "Ada Winter", "interest_person")):
            with self.subTest(field=field):
                track = dict(song(1), music={"title":"Winter Sky", field:who})
                other = dict(self.cards[1], context=f"{who} · Poetry reading")
                facts = [track, other]
                data, _ = packet(facts, finding(target, who, 2, parent="Literature"),
                                 finding("topic", "Poetry", 2))
                review = policy.select(data, owner="fixture")
                self.assertEqual([q["subject"] for q in review["questions"]], ["Poetry"])
                self.assertEqual(review["outcomes"], {"c1":"exclude", "c2":"ask"})
                self.assertEqual(data["evidence"], facts)

    def test_saved_role_only_finding_needs_independent_identity_classification(self):
        from test_composition_contract import finding, packet
        from test_live_card_policy import policy
        from written_ontology import public_names
        from swipe_receipts import digest

        who = "North Star"
        facts = [dict(self.cards[0], context="Poetry reading by North Star")]
        data, _ = packet(facts, finding("interest_person", who, 1, parent="Literature"))
        entry = data["eligibility"]["c1"]
        decision, = entry["decisions"]
        self.assertTrue(decision.pop("nonmusic_identity"))
        entry["decision_sha256"] = digest(decision)
        for music, count in ((True, 0), (None, 0), (False, 1)):
            directory = public_names.Catalogue.published([], identities=[("person", "identity", music, [who])])
            out = policy.select(data, owner="fixture", directory=directory)
            self.assertEqual(len(out["questions"]), count)
            if count:
                self.assertIs(out["questions"][0]["structure"]["nonmusic_identity"], True)
            else:
                self.assertEqual(out["outcomes"], {"c1":"exclude"})

    def test_known_music_identity_or_homonym_vetoes_even_a_new_explicit_identity(self):
        from test_composition_contract import finding, packet
        from test_live_card_policy import policy
        from written_ontology import public_names
        who = "Rain Owls"
        facts = [dict(self.cards[0], context="Interview with Rain Owls")]
        data, _ = packet(facts, finding("interest_group", who, 1, parent="Visual arts"))
        music = ("group", "m", True, [who])
        for known in ([music], [music, ("group","a",False,[who])]):
            directory = public_names.Catalogue.published([], identities=known)
            result = policy.select(data, owner="fixture", directory=directory)
            self.assertFalse(result["questions"])
            self.assertEqual(result["outcomes"], {"c1":"exclude"})

    def test_recording_alone_cannot_support_other_media_actions(self):
        for form in ("game", "screen", "book"):
            job = direct_claims.investigation([
                dict(self.cards[0], source="music_library", action="Saved", context="Orchard House Soundtrack"),
                dict(self.cards[1], source="chatgpt", action="said", context="Finished Orchard House")])
            _, proposal = direct(form, "Orchard House", 1)
            proposal["evidence"][0]["ids"] = [1, 2]
            raw = dict(findings=[proposal])
            finding, = sol._validate(job, raw)["items"]
            self.assertEqual(finding["roles"][job.cards[0]["id"]], "context")
            self.assertNotEqual(finding["roles"][job.cards[1]["id"]], "context")

    def test_out_of_packet_and_wrong_action_rejected(self):
        finding = direct("screen", "Orchard House", 1)[1]
        for role, ids, code in (("targeted", [3], "unknown-id"),
                                ("enjoyment_diagnostic", [1], "invalid-enjoyment")):
            row = dict(finding, evidence=[dict(role=role, ids=ids)])
            result = sol._validate(self.job, dict(findings=[row]))
            self.assertFalse(result["claims"])
            self.assertEqual(result["rejected"], {code: 1})

    def test_calendar_duty_drops_earlier_findings_citing_the_entry_or_its_mirror(self):
        from test_composition_contract import bound, finding
        meeting = dict(self.cards[0], source="outlook_calendar", action="Scheduled entry",
                       context="Materials lab meeting", event="lab-meeting")
        mirror = dict(meeting, id="apple-copy", source="apple_calendar")
        _, result = bound([meeting, mirror, self.cards[1]],
                          finding("activity", "attending lab meetings", 1),
                          finding("topic", "materials science", 2, 3),
                          finding("activity", "presenting research", 1, role="duty"))
        self.assertEqual(result["items"], [])
        self.assertEqual(sum(result["rejected"].values()), 3)

    def test_independent_topic_and_private_calendar_hobby_survive_a_work_duty(self):
        from test_composition_contract import bound, finding
        meeting = dict(self.cards[0], source="outlook_calendar", action="Scheduled entry",
                       context="Materials lab meeting", event=None)
        reading = dict(self.cards[1], context="History of materials science")
        hobby = dict(meeting, id="hobby", source="apple_calendar", context="Cello practice at home")
        _, result = bound([meeting, reading, hobby],
                          finding("topic", "materials science", 1, role="duty"),
                          finding("topic", "materials science", 2),
                          finding("activity", "playing cello", 3))
        self.assertEqual([(i["slot"], i["claim"]["ids"]) for i in result["items"]],
                         [(2, [reading["id"]]), (3, [hobby["id"]])])

    def test_invalid_duty_citations_cannot_suppress_valid_findings(self):
        from test_composition_contract import bound, finding
        calendar = dict(self.cards[0], source="google_calendar", action="Scheduled entry",
                        context="Pottery studio booking")
        saved = dict(self.cards[1], context="Ceramic glazes")
        for invalid in ((2,), (3,), (1, 3)):
            with self.subTest(invalid=invalid):
                _, result = bound([calendar, saved],
                                  finding("activity", "making pottery", *invalid, role="duty"),
                                  finding("activity", "making pottery", 1),
                                  finding("topic", "ceramic glazes", 2))
                self.assertEqual([i["slot"] for i in result["items"]], [2, 3])
                self.assertEqual(sum(result["rejected"].values()), 1)

    def test_action_basis_requires_exact_direct_evidence(self):
        for action, basis in (("Played", "observed"), ("said", "reported"),
                              ("Game in library", "inferred"), ("Unverified AI interpretation", "inferred")):
            card = dict(self.cards[0], action=action)
            if action == "Unverified AI interpretation":
                card.update(source="chatgpt")
            packet = direct_claims.investigation([card])
            raw = dict(findings=[direct("game","Orchard House",1,"diagnostic")[1]])
            item, = sol._validate(packet, raw)["items"]
            self.assertEqual(item["annotation"]["basis"], basis)

    def test_literal_typed_work_uses_its_action_when_clue_omitted(self):
        job = self.job
        row = dict(t="interest_work", s=[], r=[["targeted", 1]])
        def item(**changes):
            raw = wire.decode(job, dict(terms=[dict(n=["Uncharted Shore"], c=[dict(row, **changes)])]))
            return sol._validate(job, raw)["items"][0]
        self.assertEqual(item()["claim"]["reason"], "Uncharted Shore (Bookmark)")
        self.assertEqual(item()["form"], "interest_work")
        self.assertEqual(item()["claim"]["ids"], ["e1"])
        for changes in [dict(t="topic"), dict(r=[["indirect", 1]]),
                        dict(r=[["targeted", 1], ["against", 2]])]:
            raw = wire.decode(job, dict(terms=[dict(n=["Uncharted Shore"], c=[dict(row, **changes), row])]))
            result = sol._validate(job, raw)
            self.assertEqual(result["rejected"], {"invalid-finding": 1})
            self.assertEqual([f["slot"] for f in result["items"]], [2])
        self.assertEqual(item(r=[["indirect", 1]], s=["Possible gift"])["claim"]["reason"],
                         "Possible gift")
