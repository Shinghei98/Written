"""Network-free synthetic checks for the private consolidation report."""
from base64 import b64encode
from copy import deepcopy
from hashlib import sha256
from html.parser import HTMLParser
import re
import unittest

if __package__:
    from . import consolidation_report as report
else:
    import consolidation_report as report


class Audit(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids, self.links, self.tags = [], [], []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        fields = dict(attrs)
        if "id" in fields:
            self.ids.append(fields["id"])
        if "href" in fields:
            self.links.append(fields["href"])


def sample():
    claims = [dict(id=i,subject=f"Topic {i}",relation="interest",status="unresolved",
                   support=[f"Source row {i}"],against=[f"Other row {i}"],
                   reason="",logic="A tentative explanation",alternative="Alternative")
              for i in (3,9,18,21,27)]
    groups = [dict(id=i,scope=scope,subject=f"Group label {i}",relation="interest",
                   members=members,target=target,sources=["Books","Activity"],
                   support=[f"Event evidence {i}"],events=1,why=f"Importance {i}",
                   rival="Another explanation",status="unresolved")
              for i,scope,members,target in [(3,"personal",[9],3),
                                             (9,"mixed",[18],9),
                                             (21,"instrumental",[],21)]]
    nodes, effects = [], []
    for k,c in zip((18,4,7),claims):
        options = (4,7,0,4) if k==18 else (0,0,0,0)
        nodes.append(dict(id=k,question=f"Question {k}?",why=f"Reason {k}",
                          next=dict(zip(report.ANSWERS,options))))
        effects.append(dict(id=k,claim=c["id"],answers={a:[f"Effect {k}/{a}"]
                                                        for a in report.ANSWERS}))
    base = dict(name="Library",source="books",claims=claims,groups=groups,effects=effects,
                wire=dict(root=18,nodes=nodes),ready_seconds=2.125,seconds=3,cost=.005)
    empty = dict(name="Private fitness",source="health",claims=[],groups=[],effects=[],
                 wire=dict(root=0,nodes=[]),seconds=1,cost=.002)
    return dict(stages=[base,empty,dict(deepcopy(base),source="combined",name="Final")])


class Checks(unittest.TestCase):
    def test_all_paths_groups_evidence_and_frozen_context(self):
        data = sample()
        before = deepcopy(data)
        html = report.render(data)
        md = report.markdown(data)
        self.assertEqual(data,before)
        audit = Audit()
        audit.feed(html)
        self.assertEqual(len(set(audit.ids)),len(audit.ids))
        self.assertGreater(len(audit.links),40)
        self.assertTrue(all(h.startswith("#") and h[1:] in audit.ids for h in audit.links))
        self.assertEqual(audit.tags.count("dt"),24)
        for output in (html,md):
            for k in (4,7,18):
                for a in report.ANSWERS:
                    self.assertEqual(output.count(f"Effect {k}/{a}"),2)
            for phrase in ("Source row 27","Other row 21","Mixed","Instrumental","Personal",
                           "Event evidence 21","No playable card","No question was selected",
                           "Health stays separate","earlier simulated Yes","No consolidated",
                           "13 answer paths","Q2 · Question 4?","B1 · Question 7?","End of stage"):
                self.assertIn(phrase,output)
        self.assertIn("| No | Effect 18/no | B1 · Question 7? |",md)
        self.assertIn("| Skip | Effect 18/skip | End of stage |",md)
        self.assertIn("| Favourite | Effect 18/favourite | Q2 · Question 4? |",md)
        self.assertIn("1 distinct event · No playable card",md)

    def test_choice_needs_exact_mixed_evidence(self):
        stage = sample()["stages"][0]
        data = dict(stages=[stage])
        for g in stage["groups"]:
            g.update(choice=4,support=["Row 40 · Synthetic"])
        for render in (report.render,report.markdown):
            self.assertNotIn("Clue for personal engagement",render(data))
        for g in stage["groups"]:
            g["support"].append("Row 4 · Synthetic")
        for render in (report.render,report.markdown):
            self.assertEqual(render(data).count("Clue for personal engagement"),1)

    def test_private_offline_and_hostile_markup(self):
        data = sample()
        bad = "本 </summary><script>bad()</script>[go](https://example.org) | x\n\n# heading"
        stage = data["stages"][0]
        stage["wire"]["nodes"][0]["question"] = bad
        stage["effects"][0]["answers"]["yes"] = [bad]
        stage["groups"][0]["subject"] = bad
        stage["groups"][0]["support"] = [bad]
        stage["name"] = bad
        html = report.render(data)
        md = report.markdown(data)
        for output in (html,md):
            self.assertNotIn("<script",output)
            self.assertIn("本 &lt;/summary&gt;",output)
        self.assertNotIn("[go](",md)
        self.assertNotIn("\n# heading",md)
        self.assertEqual(next(row for row in md.splitlines() if row.startswith("| Yes ")).count("|"),4)
        self.assertIn("default-src 'none'",html)
        self.assertNotIn("unsafe-inline",html)
        css, = re.findall(r"<style>(.*?)</style>",html,flags=re.S)
        self.assertIn("sha256-"+b64encode(sha256(css.encode()).digest()).decode(),html)
        audit = Audit()
        audit.feed(html)
        self.assertTrue(all(h.startswith("#") for h in audit.links))

    def test_abstention_and_partial_have_distinct_meaning(self):
        data = dict(stages=[sample()["stages"][1]],partial=True)
        for render in (report.render,report.markdown):
            output = render(data)
            self.assertIn("Partial results",output)
            self.assertEqual(output.count("No question was selected"),1)
        data["incomplete"] = dict(source="combined",name="Joint review",status="incomplete",
                                  seconds=20,cost=.35,input_tokens=123,output_tokens=200)
        for render in (report.render,report.markdown):
            output = render(data)
            self.assertIn("Joint review is incomplete.",output)
            self.assertEqual(output.count("No question was selected"),1)

    def test_reject_wrong_group_and_branch_references(self):
        for issue in ("duplicate","missing member","wrong target","wrong effect","unknown answer",
                      "bad next","cycle","unreachable","unknown scope","missing favourite"):
            data = sample()
            stage = data["stages"][0]
            groups = stage["groups"]
            root = stage["wire"]["nodes"][0]
            effect = stage["effects"][0]
            if issue=="duplicate":
                groups.append(groups[0])
            elif issue=="missing member":
                groups[0]["members"].append(500)
            elif issue=="wrong target":
                groups[0]["target"] = 500
            elif issue=="wrong effect":
                effect["claim"] = 200
            elif issue=="unknown answer":
                effect["answers"]["other"] = []
            elif issue=="bad next":
                root["next"]["yes"] = True
            elif issue=="cycle":
                root["next"]["yes"] = root["id"]
            elif issue=="unreachable":
                root["next"]["no"] = 0
            elif issue=="unknown scope":
                groups[0]["scope"] = "task"
            else:
                del effect["answers"]["favourite"]
            for render in (report.render,report.markdown):
                with self.subTest(issue=issue,format=render.__name__), self.assertRaises(ValueError):
                    render(data)
