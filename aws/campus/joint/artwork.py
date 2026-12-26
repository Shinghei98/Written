"""Bounded, single-lease sticker rehearsal for the isolated written-replay project.

The task definition must pin stacks_phone.DIGEST. The command contains only
verified sources, never a key, connection string, owner or ticket.
"""
from base64 import b64encode
from hashlib import sha256
import inspect
from pathlib import Path
import re
import zlib

from aws.campus.dispatch.commands import _launch


def _fixture(lane, step, payload):
    """Synthetic *responses*, including a simulated review. No quality claim."""
    import base64
    from io import BytesIO
    import json
    from PIL import Image, ImageDraw, ImageFont

    if step == "paint":
        if lane == "pet":
            raw = Image.new("RGBA", (1024, 1024))
            d = ImageDraw.Draw(raw)
            d.polygon([(156, 110), (488, 332), (852, 110), (768, 650), (254, 650)], "#b75c33")
            d.ellipse((198, 285, 820, 845), "#ca7242")
            d.ellipse((346, 513, 684, 802), "#f7e6cb")
            for x, y in ((348, 492), (676, 492), (512, 592)):
                d.ellipse((x-23, y-25, x+23, y+25), "#312f30")
        else:
            raw = Image.new("RGB", (1024, 1536), "#f39b46")
            d = ImageDraw.Draw(raw)
            d.ellipse((555, 90, 930, 465), "#dd4026")
            d.rectangle((0, 842, 1024, 1536), "#104865")
            ivory = "#fff3cf"
            d.arc((128, 177, 890, 1575), 180, 360, ivory, 53)
            d.text((60, 1190), "ST. LOUIS", fill=ivory, font=ImageFont.load_default(size=156), stroke_width=3)
        stream = BytesIO()
        raw.save(stream, "PNG")
        return {"data": [{"b64_json": base64.b64encode(stream.getvalue()).decode("ascii")}]}
    output = []
    if lane == "pet":
        verdict = {k: True for k in payload["text"]["format"]["schema"]["required"]}
        if "cutout_issue" in verdict:
            verdict["cutout_issue"] = "none"
    elif step == "discovery":
        verdict = dict(verified=True, landmark="Gateway Arch", scene="Stainless steel arch on the riverfront.")
        output.append(dict(type="web_search_call", status="completed",
                           action=dict(sources=[dict(url="https://synthetic.invalid/arch")])))
    else:
        verdict = dict(title="ST. LOUIS", reference_title="HONG KONG", landmark_matches=True,
                       same_series=True, clean_print=True, issues=[])
    output.append(dict(type="message", content=[dict(type="output_text", text=json.dumps(verdict))]))
    return dict(status="completed", output=output)


def _retain(lane, response, connect, report):
    """Preserve only an authorized synthetic provider sample before review."""
    from base64 import b64decode
    from hashlib import sha256
    report["step"] = "retain"
    item, = response["data"]
    raw = b64decode(item["b64_json"], validate=True)
    maximum = (10 if lane == "pet" else 20) * 1024 * 1024
    if not 67 <= len(raw) <= maximum or not raw.startswith(bytes.fromhex("89504e470d0a1a0a")):
        raise ValueError("invalid-sample")
    # The database requires an active lease for this test login and allows
    # only its first sample. No function here writes to a published row.
    with connect() as db:
        if db.execute("select written_unified.retain_sample(%s::bytea)", (raw,)).fetchone() != (True,):
            raise PermissionError("sample-denied")
    report.update(previewSHA256=sha256(raw).hexdigest(), previewBytes=len(raw), step="paint")


def _artist(lane, live, key, report, sample_connection=None):
    """Meter the production artist at its HTTP boundary, without automatic retries."""
    import json
    if sample_connection is not None and not live:
        raise ValueError("live-only")
    if lane == "pet":
        from pet_artist import PetArtist as Base
        stages = ("screen", "paint", "review")
        schemas = ("pet_source", None, "pet_review")
        image_path = "/v1/images/generations"
    else:
        from origin_art_worker import Illustrator as Base
        stages = ("discovery", "paint", "review")
        schemas = ("city_landmark", None, "city_print_review")
        image_path = "/v1/images/edits"

    def note_review(response):
        # Diagnostics only. Never copy model-supplied field names, text or errors.
        fields = ("likeness", "clean_cutout", "watercolor", "abstract_style", "readable_at_small_size")
        try:
            message, = [item for item in response["output"] if item["type"] == "message"]
            part, = message["content"]
            if response["status"] != "completed" or part["type"] != "output_text":
                return
            verdict = json.loads(part["text"])
            if isinstance(verdict, dict):
                report["reviewChecks"] = {k: verdict[k] for k in fields if type(verdict.get(k)) is bool}
        except (KeyError, TypeError, ValueError, RecursionError):
            pass  # The artist still validates the original response and rejects malformed reviews.

    class Artist(Base):
        def _post(self, path, payload, *args):
            calls = report["calls"]
            n = len(calls)
            if n >= 3 or path != (image_path if n == 1 else "/v1/responses"):
                raise RuntimeError("request-limit")
            step = stages[n]
            report["step"] = step
            if step == "paint":
                model = "gpt-image-2.6-sunburst" if lane == "pet" else "gpt-image-2.5-sunburst"
                if payload.get("n") != 1 or payload.get("model") != model:
                    raise RuntimeError("art-scope")
                prompt = payload["prompt"]
            else:
                if (payload["text"]["format"]["name"] != schemas[n] or payload.get("store") is not False
                        or payload.get("model") != "gpt-5.4"):
                    raise RuntimeError("reader-scope")
                payload = dict(payload, max_output_tokens=2048)
                if payload.get("tools"):
                    if step != "discovery":
                        raise RuntimeError("tool-scope")
                    payload["max_tool_calls"] = 2
                prompt = payload["input"][0]["content"][0]["text"]
            if lane == "pet":
                if json.loads(prompt.split("\nVisual record: ")[-1]) != "Dog · Corgi · Red":
                    raise RuntimeError("pet-scope")
            elif step == "discovery":
                if json.loads(prompt.split("Place data: ")[-1]) != dict(city="St. Louis", country="US"):
                    raise RuntimeError("city-scope")
            calls.append(step)
            if live:
                result = super()._post(path, payload, *args)
                if step == "paint" and sample_connection is not None:
                    _retain(lane, result, sample_connection, report)
            else:
                if lane == "pet":
                    verify, = args
                    verify()
                result = _fixture(lane, step, payload)
            if lane == "pet" and step == "paint":
                report["step"] = "finish"
            elif lane == "pet" and step == "review":
                note_review(result)
            # Return the same response. Publication still requires review and a valid ticket.
            return result

    if lane == "pet":
        # Only the artist's validated, fixed-vocabulary rejection code may leave the worker.
        return Artist(key, report_cutout=lambda code: report.update(cutoutIssue=code))
    return Artist(key)


def _binding(lane, env, live):
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    project = "cijwovvfnudkphjhlvxs"
    role = "written_joint_" + lane + "_job"
    model = "WRITTEN_" + lane.upper() + "_API_KEY"
    sensitive = {"WRITTEN_ORIGIN_API_KEY", "WRITTEN_PET_API_KEY", "OPENAI_API_KEY",
                 "SUPABASE_SERVICE_ROLE_KEY", "WRITTEN_TEST_BROKER", "WRITTEN_TEST_LOGIN"}
    if (sensitive.intersection(env) != ({model} if live else set())
            or env.get("SUPABASE_URL", "https://" + project + ".supabase.co") != "https://" + project + ".supabase.co"
            or any(k.startswith("PG") for k in env)):
        raise ValueError("credentials")
    key = env.pop(model).strip() if live else "fixture"
    db = conninfo_to_dict(env.pop("WRITTEN_DATABASE_URL"))
    if (not key or db.get("host") != "aws-0-us-east-1.pooler.supabase.com" or db.get("port") != "6543"
            or db.get("user") != role + "." + project or db.get("dbname", "postgres") != "postgres"
            or not db.get("password") or "hostaddr" in db or "service" in db):
        raise ValueError("database")
    dsn = make_conninfo(host=db["host"], port=6543, user=db["user"], password=db["password"],
                        dbname="postgres", sslrootcert="/app/aws/ingestion/supabase-ca.pem", sslmode="verify-full")
    return project, role, key, dsn


def _permissions(db, lane, role):
    needed = {
        "pet": ("lease_pet_art()", "pet_ticket_current(uuid)", "finish_pet_art(uuid,text,bytea)"),
        "origin": ("lease_origin_art()", "origin_ticket_current(uuid)", "finish_origin_art(uuid,text,bytea)",
                   "fail_origin_art(uuid)"),
    }
    if db.execute("""
        select current_user::text = %s
          and has_schema_privilege(current_user, 'written_unified','usage')
          and not has_table_privilege(current_user,'written_unified.pet_art','select')
          and not has_table_privilege(current_user,'written_unified.origin_art','select')
          and not has_table_privilege(current_user,'written_unified.personality_claim_reports','select')
        """, (role,)).fetchone() != (True,):
        raise PermissionError("grants")
    for kind, functions in needed.items():
        for fn in functions:
            if db.execute("select has_function_privilege(current_user,%s::text,'execute')",
                          ("written_unified." + fn,)).fetchone() != (lane == kind,):
                raise PermissionError("queue-binding")


def _worker(report, lane, live, check, retain):
    import os
    import psycopg
    import signal
    import threading
    import sticker_worker
    report.update(step="configuration", calls=[], lane=lane, transport="live" if live else "simulated")
    mode = os.environ.get("WRITTEN_TEST_CHECK", "0")
    if mode not in ("0", "1"):
        raise ValueError("preflight")
    report["check"] = check or mode == "1"
    os.environ["WRITTEN_ORIGIN_FINISHER"] = "portable"
    project, role, key, dsn = _binding(lane, os.environ, live)

    def connect():
        return psycopg.connect(dsn, prepare_threshold=None, connect_timeout=12, gssencmode="disable")

    report["step"] = "grants"
    with connect() as db:
        _permissions(db, lane, role)
        if retain and (not live or db.execute("""
            select has_function_privilege(current_user,'written_unified.retain_sample(bytea)','execute')
              and not has_table_privilege(current_user,'written_unified.art_review_samples','select')
            """).fetchone() != (True,)):
            raise PermissionError("sample-permissions")
    artist = _artist(lane, live, key, report, connect if retain else None)
    if lane == "pet" and live:
        report["step"] = "model-access"
        artist.check_access()
    if report["check"]:
        return

    def no_archive(*args):
        raise PermissionError("description-only")

    if lane == "pet":
        def work():
            return sticker_worker.pet_once(connect, project, artist, read=no_archive)
    else:
        from origin_art_worker import Editions, Place, process_one
        editions = Editions()
        if editions.lookup(Place("St. Louis", "US")) is not None:
            raise ValueError("bundled-city")
        def work():
            return process_one(connect, editions, artist)
    report["step"] = "lease"
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    closed, _ = sticker_worker.drain(work, stop, 1)
    report["closed"] = closed
    if (closed == 1 and len(report["calls"]) != 3) or (not closed and report["calls"]):
        raise RuntimeError("incomplete")


def worker(lane, live=False, check=False, *, retain=False):
    """Return one Python -c argument for a task definition, never a RunTask override."""
    if lane not in ("pet", "origin") or type(live) is not bool or type(check) is not bool:
        raise ValueError("lane")
    if type(retain) is not bool or (retain and not live):
        raise ValueError("opt-in live samples only")
    tools = Path(__file__).resolve().parents[3] / "tools"
    modules = ["sticker_worker"]
    modules += ["pet_reference", "pet_artist"] if lane == "pet" else ["origin_art_worker"]
    payload = {}
    for name in modules:
        raw = (tools / (name + ".py")).read_bytes()
        raw = re.sub(rb"\bprivate\.(?=(?:lease_|finish_|fail_|pet_ticket_current|origin_ticket_current))",
                     b"written_unified.", raw)
        compile(raw, name, "exec")
        payload[name] = (sha256(raw).hexdigest(), b64encode(zlib.compress(raw, 9)).decode("ascii"))
    code = "\n".join(inspect.getsource(f) for f in (_launch, _fixture, _retain, _artist, _binding, _permissions, _worker))
    code += f"\n_launch({payload!r}, _worker, {lane!r}, {live!r}, {check!r}, {retain!r})\n"
    compile(code, "<joint-staging>", "exec")
    if len(code.encode()) > 40000:
        raise ValueError("task-definition-budget")
    return code
