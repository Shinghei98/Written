"""US-route staging-only model transport. No dispatch, storage or queue substitutes."""
import json
import sol_wire

PROJECT = "cijwovvfnudkphjhlvxs"


def validate(ref, pipeline, flag):
    if flag is None and ref != PROJECT:
        return False
    if flag == "synthetic-chess-v1" and ref == PROJECT and pipeline == "campus-us-sol61":
        return True
    raise ValueError("replay-binding")


def send(body):
    request = json.loads(body)
    text, *images = request["input"][0]["content"]
    model = request["model"]
    if model == "us.openai.gpt-6-luna" and len(images) == 1:
        wire = {"o": [[1, "Black and white checkerboard."]]}
    elif model == "us.openai.gpt-6.1-sol" and not images:
        rows = json.loads(text["text"].partition(sol_wire.MARKER)[2])["evidence"]
        events = [r[0] for r in rows if r[1:3] == ["chatgpt", "did"]]
        context = [r[0] for r in rows if r[1] in {"photos", "amazon"}]
        if len(events) != 2 or not context:
            raise ValueError("unexpected-evidence")
        wire = dict(terms=[dict(n=["playing chess"], c=[dict(t="activity",
            s=["Played chess on two different dates."], r=[["diagnostic", *events], ["context", *context]])])])
    else:
        raise ValueError("unexpected-model")
    return dict(status="completed", model=model, store=False, output=[dict(type="message", role="assistant",
                content=[dict(type="output_text", text=json.dumps(wire))])])
