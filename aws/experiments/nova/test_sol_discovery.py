"""Synthetic imports only. No provider, sealed predictions or saved labels."""
from dataclasses import replace
import json
import unittest

from automatic_evidence import Vocabulary
from sol_observations import project
import sol_discovery as d


def row(source="amazon", action="Ordered", context="Copper embossing tools", ref="private-row"):
    return dict(source=source, action=action, id=ref, context=context, date=None, event="private-event")


def reply(*terms):
    packet = json.dumps(dict(terms=list(terms)))
    return dict(stopReason="end_turn",output=dict(message=dict(role="assistant", content=[dict(text=packet)])))


def finding(target="activity", relation="experience", role="indirect", number=1, name="Metal embossing"):
    return dict(n=[name],c=[dict(k=relation,t=target,s=["Tools suggest practice or a gift."],r=[[role,number]])])


def screen(items, allow=True):
    words = {"bird","branch","metal","train","travel","copper"}
    vocab = Vocabulary(words,[],[])
    return project(items, vocabulary=lambda _:vocab, public=words, retail=words,
                   details=lambda r:dict(labels=["branch","bird"]) if r.get("photo") else {},
                   permit=lambda r,k,v:allow)


class DiscoveryTest(unittest.TestCase):
    def test_pre_model_only(self):
        with self.assertRaises(ValueError):
            screen([dict(row(),hypothesis="A profession")])
        with self.assertRaises(ValueError):
            screen([dict(row("photos","Screenshot","AI description"),photo=True)])
        for source in ("location","health"):
            self.assertEqual([], screen([row(source)]))
            with self.assertRaises(ValueError):
                d.prepare([row(source)])
        for field in ("claim","scan","caption","answer","testimony"):
            with self.assertRaises(ValueError):
                d.prepare([dict(row(), **{field:"prior"})])

    def test_factual_projection(self):
        card = screen([dict(row("photos","Camera capture",""),photo=True,upload_sha256="sensitive")])[0]
        self.assertEqual(card["context"], "bird branch")
        self.assertNotIn("sensitive",str(card))
        self.assertNotIn("embossing tools", str(screen([row()],False)))
        music = dict(row("music_library","Library track"),music=dict(title="Painted Wood",
                     composer="River Lake",album="Floor",artist="XYZ",playlist="No release"),
                     music_activity=dict(plays=7,skips=2,last_played="private-date"))
        mirror = dict(music,source="apple_music",id="second")
        req = d.prepare(screen([dict(music,mirror=mirror)]))
        self.assertEqual(len(req.job.cards),1)
        for value in ("River Lake","same_entry","plays","skips","composer"):
            self.assertIn(value,req.body.decode())
        for value in ("No release","private-date","private-event","private-row"):
            self.assertNotIn(value,req.body.decode())

    def test_no_answers_and_exact_ledger(self):
        req = d.prepare([row(),row("youtube","Liked video","Metal leaf", "local-video")])
        message = json.loads(req.body)["messages"][0]["content"][0]["text"]
        self.assertTrue(message.startswith(d.direct_claims._GLOBAL, message.index(d.direct_claims._GLOBAL)))
        self.assertNotIn("prior_confirmations",message)
        self.assertEqual(json.loads(message.split(d.sol_wire.MARKER)[1]),req.job.payload)
        self.assertEqual(d.discover(req.job.cards, lambda b: reply(finding()))["rejected"],{})
        req.job.cards.reverse()
        with self.assertRaises(ValueError):
            d.parse(req,reply(finding()))
        with self.assertRaises(ValueError):
            d.parse(replace(req,body=b"{}"),reply(finding()))

    def test_relationships_and_ids(self):
        req = d.prepare([row()])
        ok = [finding("topic",rel) for rel in ("interest","preference","aspiration")]
        bad = [finding(number=0),finding(number=True),finding(relation="habit"),
               finding(relation="interest"),finding(role="against"),finding(relation="maybe"),
               finding("topic","following")]
        result = d.parse(req,reply(*bad, {},*ok,finding()))
        self.assertEqual(sum(result["rejected"].values()),len(bad)+1)
        self.assertEqual([r["relation"] for r in result["rows"] if not r["issue"]],
                         ["interest","preference","aspiration","experience"])
        self.assertEqual(result["rows"][-1]["item"]["claim"]["ids"],["private-row"])

    def test_uncertain_sources(self):
        for card,subject in [
                (row("chatgpt","Unverified AI interpretation","craft"),finding()),
                (row("outlook_calendar","Scheduled entry","craft"),finding()),
                (row("steam","Game in library","Hex · Never played"),finding("game",name="Hex"))]:
            self.assertTrue(d.parse(d.prepare([card]),reply(subject))["rows"][0]["issue"])

    def test_truncated(self):
        with self.assertRaises(ValueError):
            d.parse(d.prepare([row()]),dict(reply(finding()),stopReason="max_tokens"))

    def test_only_missing_separator_brace(self):
        first,second = finding(name="Lamp making"),finding(name="Glasswork")
        msg = reply(first,second)
        text = msg["output"]["message"]["content"][0]
        text["text"] = text["text"].replace(']}, {"n":', '], {"n":')
        obj,offsets = d.document(msg)
        self.assertEqual(len(offsets),1)
        self.assertEqual(obj,{"terms":[first,second]})
        text["text"] = text["text"][:-1]
        with self.assertRaises(ValueError):
            d.document(msg)

    def test_not_participation(self):
        for s,a,t in [("photos","Screenshot","bird"),("steam","Game in library","Hex · Never played"),
                      ("youtube","Liked video","Tide poker")]:
            self.assertTrue(d.parse(d.prepare([row(s,a,t)]),reply(finding()))["rows"][0]["issue"])
        with self.assertRaises(ValueError):
            screen([row("youtube","Some untrusted action","copper")],False)

    def test_opposition(self):
        a,b,c = row(),row(ref="second"),dict(row(ref="third"),event="unrelated")
        f = finding()
        f["c"][0]["r"].append(["against",2])
        req = d.prepare([a,b,c])
        self.assertEqual("no-support",d.parse(req,reply(f))["rows"][0]["issue"])
        f["c"][0]["r"][0].append(3)
        self.assertFalse(d.parse(req,reply(f))["rows"][0]["issue"])
        f = finding("topic","following")
        f["c"][0]["r"][0].append(3)
        self.assertFalse(d.parse(req,reply(f))["rows"][0]["issue"])

    def test_same_frame(self):
        a = dict(row("photos","Saved image",""),photo=True,image_sha256="same")
        items = screen([a,dict(a,id="copy",event="another")])
        self.assertEqual(items[0]["event"],items[1]["event"])

    def test_explicit_dislike(self):
        a = dict(row("apple_music","Rating"),music=dict(title="Passing cloud"),
                 music_activity=dict(rating="disliked",stars=1))
        visible = screen([a])
        self.assertEqual(visible[0]["music_activity"],dict(rating=-1, stars=1))
        f = finding("interest_work","interest",name="Passing cloud")
        self.assertEqual("no-support",d.parse(d.prepare(visible),reply(f))["rows"][0]["issue"])
        self.assertEqual([],screen([dict(a,music=dict(title="copper"))],False))

    def test_duty_across_sections(self):
        cards = [row("apple_calendar","Scheduled entry","training"),
                 dict(row(ref="tools"),event="separate-event")]
        first = d.prepare(cards,page="experience")
        second = d.prepare(cards,page="topics",brief=True)
        other = finding("topic","interest")
        other["c"][0]["r"].append(["targeted",2])
        self.assertFalse(d.parse(second,reply(other))["rows"][0]["issue"])
        result = d.parse_sections([(first,reply(finding(role="duty"))),(second,reply(other))])
        self.assertEqual(result["rejected"],{"work-calendar-event":2})
        with self.assertRaises(ValueError):
            d.parse_sections([(first,reply(finding())),(d.prepare(cards[::-1]),reply(other))])

    def test_media_vs_action(self):
        for src in ("netflix","prime_video"):
            req = d.prepare([row(src,"Watched","Glasswork")])
            self.assertEqual("depiction-only",d.parse(req,reply(finding()))["rows"][0]["issue"])
            self.assertFalse(d.parse(req,reply(finding("screen",name="Glasswork")))["rows"][0]["issue"])

    def test_sections_do_not_change_inventory(self):
        records = [row(),row("youtube","Liked video","Metal leaf", "local-video")]
        req = d.prepare(records)
        for page in d.PAGES:
            other = d.prepare(records,page=page)
            self.assertEqual(req.job.payload,other.job.payload)
            part = json.loads(other.body)["messages"][0]["content"][0]["text"]
            payload,remaining = json.JSONDecoder().raw_decode(part.split(d.sol_wire.MARKER)[1])
            self.assertEqual(payload,req.job.payload)
            self.assertNotEqual(req.binding,other.binding)
        with self.assertRaises(ValueError):
            d.prepare(records,page="unknown")
