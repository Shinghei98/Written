"""Create a private study, pin the evaluation protocol and freeze each wave."""

from __future__ import annotations

import sqlite3
import tempfile
from contextlib import closing
from datetime import date
from pathlib import Path

from ..model_v0 import store
from ..model_v0.benchmark import save_report
from ..model_v0.intake import digest, encode, read
from ..model_v0.release import VERSION, WEIGHTS_SHA256
from . import PROTOCOL, WAVES
from .records import now

HERE = Path(__file__).resolve().parent
SLOTS = range(1, 31)


def person(n):
    if type(n) is not int or n not in SLOTS:
        raise ValueError("Use a participant number from 1 to 30")
    return f"DATA-{n}"


def role(n):
    person(n)
    return (
        "discovery"
        if n <= 5
        else "refinement"
        if n <= 10
        else "development"
        if n <= 20
        else "evaluation"
    )


def template(name, value):
    token = f"__{name.upper()}__"
    source = (HERE / f"{name}.html").read_text(encoding="utf-8")
    if source.count(token) != 1:
        raise ValueError("Invalid HTML template")
    payload = (
        encode(value)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return source.replace(token, payload)


def location(root, n, wave):
    if wave not in WAVES or (root / ".written-research").read_text() != PROTOCOL:
        raise ValueError("Invalid research folder or wave")
    return root / person(n) / wave


def _blank(folder, participant, wave):
    folder.mkdir(parents=True, mode=0o700, exist_ok=True)
    if not (folder / "context.html").exists():
        store.publish(
            folder / "context.html",
            template("context", {"participant_id": participant, "wave": wave}),
        )


def init(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    store.publish(root / ".written-research", PROTOCOL)
    for n in range(1, 21):
        _blank(location(root, n, "baseline"), person(n), "baseline")


def protocol_signature(reader, prompt):
    if not all(isinstance(x, str) and x.strip() for x in (reader, prompt)):
        raise ValueError(
            "An evaluation freeze needs the actual reader and prompt version"
        )
    package = store.HERE.parent
    shared = (
        "graph",
        "models",
        "mapping",
        "normalize",
        "scoring",
        "safety",
        "source_policy",
        "recency",
        "providers/base",
        "healthkit",
    )
    files = [
        *HERE.glob("*.py"),
        *HERE.glob("*.html"),
        *store.HERE.glob("*.py"),
        *store.HERE.glob("*.html"),
        *(package / (name + ".py") for name in shared),
        *store.ONTOLOGY.glob("*.csv"),
    ]
    return {
        "protocol": PROTOCOL,
        "ranker": VERSION,
        "weights": WEIGHTS_SHA256,
        "reader": reader,
        "prompt": prompt,
        "implementation": digest(
            {
                str(f.relative_to(package.parents[1])): f.read_text(encoding="utf-8")
                for f in files
            }
        ),
    }


def lock(root, reader, prompt):
    location(root, 21, "baseline")
    path = root / "evaluation-lock.json"
    data = protocol_signature(reader, prompt)
    with path.open("x", encoding="utf-8") as f:
        f.write(encode({"frozen": now(), "configuration": data, "id": digest(data)}))
    path.chmod(0o600)
    for n in range(21, 31):
        _blank(location(root, n, "baseline"), person(n), "baseline")


def check_lock(root, n, reader=None, prompt=None):
    if role(n) != "evaluation":
        return None
    file = root / "evaluation-lock.json"
    if not file.is_file():
        raise ValueError(
            "Freeze the evaluation protocol before collecting responses from participants 21–30"
        )
    data = read(file)
    cfg = data["configuration"]
    if (
        cfg != protocol_signature(cfg["reader"], cfg["prompt"])
        or data["id"] != digest(cfg)
        or (reader is not None and (reader, prompt) != (cfg["reader"], cfg["prompt"]))
    ):
        raise ValueError(
            "Reader, prompt or implementation changed after the evaluation freeze"
        )
    return data["id"]


def inspect_model(directory):
    file = directory / "case.sqlite3"
    with closing(sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        return store._meta(db)


def _copy(source, target):
    with (
        closing(
            sqlite3.connect(
                (source / "case.sqlite3").resolve().as_uri() + "?mode=ro", uri=True
            )
        ) as src,
        closing(sqlite3.connect(target / "case.sqlite3")) as dest,
    ):
        src.backup(dest)
    (target / "case.sqlite3").chmod(0o600)


def _prior(root, n, wave):
    for prior in reversed(WAVES[: WAVES.index(wave)]):
        directory = location(root, n, prior)
        if (directory / "model/case.sqlite3").exists():
            return directory
    if wave != "baseline":
        raise ValueError("Prepare the baseline before a follow-up")
    return None


def _different(root, info, prior, db):
    inventory = digest(
        db.execute(
            "SELECT DISTINCT source,stable_id FROM evidence ORDER BY source,stable_id"
        ).fetchall()
    )
    for path in root.glob("DATA-*/*/model/case.sqlite3"):
        existing = inspect_model(path.parent)
        if (
            info["input_sha256"] == existing["input_sha256"]
            or inventory == existing["research"]["inventory"]
        ):
            raise ValueError(
                "Snapshot already included. Use revisit for a follow-up without new observations."
            )
    if prior and date.fromisoformat(info["snapshot"][:10]) <= date.fromisoformat(
        inspect_model(prior / "model")["snapshot"][:10]
    ):
        raise ValueError("The new data must have a later snapshot date")
    return inventory


def _reset_review(db, wave):
    """Ask again about the same predictions, with independent exposure and answer IDs."""
    old = store.packet(db)
    run = digest([PROTOCOL, old["run_id"], wave, "revisit"])[:24]
    db.execute("UPDATE meta SET payload=? WHERE name='run_id'", (encode(run),))
    db.execute("DELETE FROM meta WHERE name='packet_id'")
    db.execute("DELETE FROM feedback")
    db.execute("DELETE FROM reference")
    fresh = store.packet(db)
    db.execute("INSERT INTO meta VALUES('packet_id',?)", (encode(fresh["packet_id"]),))
    store._write_state(db, store.replay(fresh, []))


def prepare(root, n, source=None, *, wave="baseline", operation="prepare"):
    """Stage a new case. Only the existing ranker can process new observations."""
    folder = location(root, n, wave)
    dest = folder / "model"
    if dest.exists():
        raise FileExistsError(
            "A frozen review already exists for this participant and wave"
        )
    prior = _prior(root, n, wave)
    if operation == "attach":
        if wave != "baseline" or role(n) == "evaluation":
            raise ValueError("Use attach only for historical development baselines")
        if inspect_model(source)["participant_id"] != person(n):
            raise ValueError("Case belongs to another participant")
    elif operation == "revisit":
        if not prior:
            raise ValueError("A revisit requires an earlier wave")
        source = prior / "model"
    elif operation != "prepare":
        raise ValueError("Unknown operation")
    frozen = check_lock(root, n)
    _blank(folder, person(n), wave)
    with tempfile.TemporaryDirectory(dir=folder) as stage:
        target = Path(stage) / "model"
        if operation == "prepare":
            # No participant answers, explanations or prior data enter this call.
            store.prepare(source, target, person(n))
        else:
            target.mkdir(mode=0o700)
            _copy(source, target)
        with store.connect(target) as db:
            info = store._meta(db)
            if info["participant_id"] != person(n):
                raise ValueError("Unexpected participant")
            if operation == "revisit":
                _reset_review(db, wave)
                inventory = info["research"]["inventory"]
            else:
                inventory = _different(root, info, prior, db)
            if frozen:
                check_lock(root, n, info["model"], info["versions"].get("prompt"))
                if info["validation"] != "reader packet":
                    raise ValueError(
                        "Held-out evaluation requires per-call evidence assignments"
                    )
            from .results import prior_topics

            run = {
                "wave": wave,
                "operation": operation,
                "created": now(),
                "cohort": role(n),
                "inventory": inventory,
                "lock": frozen,
                "protocol": PROTOCOL,
                "prior_wave": prior.name if prior else None,
                "prior_topics": prior_topics(prior) if prior else [],
            }
            db.execute(
                "INSERT OR REPLACE INTO meta VALUES('research',?)", (encode(run),)
            )
            review = store.packet(db)
            save_report(db, target)
            if operation != "prepare":
                html = store.render("review.html", "__WRITTEN_DATA__", review)
                store.publish(target / "review.html", html)
            else:
                store.publish(
                    target / "context.html",
                    (folder / "context.html").read_text(encoding="utf-8"),
                )
        target.rename(dest)
    for w in WAVES[1:]:
        _blank(location(root, n, w), person(n), w)
    return folder
