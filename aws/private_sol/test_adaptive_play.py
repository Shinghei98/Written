"""Synthetic, offline checks for the private player and its four controls."""
from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from . import adaptive_play as player
    from . import discovery_report as review
else:
    import adaptive_play as player
    import discovery_report as review


def stage(source="books", empty=False):
    nodes, effects, claims = [], [], []
    stage = dict(source=source, name=source.title(), effects=effects, claims=claims,
                 wire=dict(root=0 if empty else 7, nodes=nodes))
    if empty:
        return stage
    for i in (7, 8, 9, 10):
        question = f"{source} question {i}?"
        links = [8, 9, 0, 10] if i == 7 else [0] * 4
        nodes.append(dict(id=i, question=question, why=f"Reason {i}",
                          next=dict(zip(player.ANSWERS, links))))
        claims.append(dict(id=i + 20, subject=f"Topic {i}", relation="interest",
                           support=["CONFIDENTIAL_SOURCE_FIELD"], status="confirmed"))
        effects.append(dict(id=i, claim=i + 20, answers={
            a: [f"{a} effect {i}", f"{a} explanation {i}"] for a in player.ANSWERS}))
    return stage


def report():
    return dict(stages=[stage(), stage("games", empty=True), stage("health"), stage("combined")])


def contents(document):
    return re.search(r'<script type="application/json" id="data">(.*?)</script>', document).group(1)


class PlayerTests(unittest.TestCase):
    def test_incomplete_request_is_separate_from_completed_stages(self):
        source = dict(stage(), cost=0.125, observations=5, seconds=2.5)
        for node in source["wire"]["nodes"]:
            node["kind"] = "consolidation"
        for claim in source["claims"]:
            claim.update(question="A question?", logic="Synthetic", against=[])
        data = dict(stages=[source])
        for render in (player.render, review.render):
            self.assertNotIn('role="note"', render(data))
        data["incomplete"] = dict(source="combined", status="incomplete", name="Joint <review>",
                                  cost=0.375, seconds=45.3, input_tokens=12450, output_tokens=1000)
        for render in (player.render, review.render):
            html = render(data)
            header = html.partition("<main")[0]
            self.assertIn("Joint &lt;review&gt; is incomplete.", header)
            self.assertIn("before a valid deck was available", header)
            self.assertIn("45.3 s", header)
            self.assertIn("12,450 input tokens and 1,000 output tokens", header)
            self.assertIn("$0.375000", header)
            self.assertIn("$0.500000", header)
            self.assertNotIn("Joint &lt;review&gt;", html.partition("<main")[2])
        self.assertEqual(len(json.loads(contents(player.render(data)))), 1)
        discovery = review.render(data)
        self.assertIn("$0.1250</strong>Estimated cost of completed stages", discovery)
        self.assertIn("4</strong>Anchor nodes", discovery)
        self.assertIn("2</strong>Simulated Yes answers", discovery)
        self.assertEqual(json.loads(contents(player.render(dict(data, stages=[])))), [])
        data["incomplete"]["source"] = source["source"]
        for render in (player.render, review.render):
            with self.assertRaises(ValueError):
                render(data)

    def test_private_file_and_escaped_payload(self):
        data = report()
        phrase = "星と海 </script><img src=x> & café"
        data["stages"][0]["wire"]["nodes"][0]["question"] = phrase
        with TemporaryDirectory() as root:
            path = Path(root, "report.json")
            path.write_text(json.dumps(data))
            output = path.with_name("Play.html")
            output.symlink_to(path)
            subprocess.run([sys.executable, "-IB", player.__file__, str(path)], check=True, capture_output=True)
            self.assertFalse(output.is_symlink())
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            self.assertEqual(json.loads(path.read_text()), data)
            html = output.read_text()
        self.assertNotIn("<img", html)
        self.assertNotIn("CONFIDENTIAL_SOURCE_FIELD", html)
        self.assertIn("default-src 'none'", html)
        self.assertNotIn("unsafe-inline", html)
        for tag in ("script", "style"):
            code, = re.findall(f"<{tag}>(.*?)</{tag}>", html, re.S)
            self.assertIn("sha256-" + b64encode(sha256(code.encode()).digest()).decode(), html)
        self.assertEqual(json.loads(contents(html))[0]["cards"]["7"]["question"], phrase)

    def test_reject_invalid_graph_or_missing_change(self):
        for issue in ("missing", "bad target", "cycle", "orphan", "duplicate", "wrong claim"):
            case = stage()
            if issue == "missing":
                del case["effects"][1]["answers"]["favourite"]
            elif issue == "bad target":
                case["wire"]["nodes"][1]["next"]["no"] = 80
            elif issue == "cycle":
                case["wire"]["nodes"][1]["next"]["skip"] = 7
            elif issue == "orphan":
                case["wire"]["root"] = 9
            elif issue == "duplicate":
                case["effects"].append(case["effects"][1])
            else:
                case["effects"][0]["claim"] = 8
            with self.subTest(issue), self.assertRaises(ValueError):
                player.render(dict(stages=[case]))

    @unittest.skipUnless(shutil.which("node"), "Optional JS runtime unavailable")
    def test_play_back_reset_resume_and_empty_stage(self):
        # Load the embedded code in a minimal in-memory DOM. No browser profile,
        # external packages, HTTP server, or network access is required.
        document = player.render(report())
        script = re.search(r"<script>(.*?)</script>", document, re.S).group(1)
        harness = r"""
const assert = require("node:assert/strict");
class Element {
  constructor() { this.children=[]; this.textContent=""; }
  append(node) { this.children.push(node); }
  replaceChildren() { this.children=[]; }
  setAttribute(name,value) { this[name]=value; }
  focus() {}
  get words() { return [this.textContent,...this.children.map(n=>n.words)].join(" "); }
}
const ids = Object.fromEntries(IDS.map(id => [id,new Element()]));
const window = {scrollTo(){}};
const document = {getElementById:id=>ids[id], createElement:()=>new Element()};
ids.data.textContent = PAYLOAD;
"""
        harness = harness.replace("IDS", json.dumps(re.findall(r' id="(\w+)"', document)))
        harness = harness.replace("PAYLOAD", json.dumps(contents(document)))
        checks = r"""
assert.match(ids.scope.words,/simulated Yes/);
assert.equal(ids.choices.children.length,4);
for (const [i, answer] of ["yes","no","skip","favourite"].entries()) {
  const target = ["books question 8?", "books question 9?", "", "books question 10?"][i];
  const button = ids.choices.children[i];
  assert.ok(button.words.includes(answer+" effect 7"));
  assert.ok(button.words.includes(target || "End of this stage"));
  button.onclick();
  assert.ok(ids.history.words.includes(answer+" explanation 7"));
  assert.equal(ids.question.words,target || "This branch is complete.");
  ids.back.onclick();
  assert.equal(ids.question.words,"books question 7?");
  assert.equal(ids.back.disabled,true);
}
ids.choices.children[1].onclick();
ids.sources.children[1].onclick();
assert.equal(ids.question.words,"No question was selected.");
assert.equal(ids.choices.children.length,0);
ids.next.onclick();
assert.match(ids.scope.words,/fitness/);
ids.stage.onchange({target:{value:"3"}});
assert.equal(ids.question.words,"combined question 7?");
ids.choices.children[0].onclick();
ids.choices.children[2].onclick();
assert.equal(ids.next.hidden,true);
assert.equal(ids.history.children.length,2);
ids.sources.children[0].onclick();
assert.equal(ids.question.words,"books question 9?");
ids.reset.onclick();
assert.equal(ids.question.words,"books question 7?");
assert.equal(ids.history.children.length,0);
"""
        result = subprocess.run(["node", "-"], input=harness + script + checks,
                                capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
