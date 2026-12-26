"""Build trusted, self-contained Python commands for the pinned hosted test image."""
from base64 import b64encode
from hashlib import sha256
import inspect
from pathlib import Path
import re
import zlib

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[2] / "tools"


def _package(names):
    payload = {}
    for name in names:
        raw = ((HERE if name == "phone_test" else TOOLS) / (name + ".py")).read_bytes()
        # Only schema-qualified SQL identifiers change. Keep the Mac's
        # local variable named "private" and the production source intact.
        raw = re.sub(rb"\bprivate\.(?=(?:lease_|finish_|fail_|pet_ticket_current|origin_ticket_current))",
                     b"written_phone.", raw).replace(b"'private'", b"'written_phone'")
        compile(raw, name, "exec")
        payload[name] = (sha256(raw).hexdigest(), b64encode(zlib.compress(raw, 9)).decode("ascii"))
    return payload


def _launch(pack, entry, *args):
    import base64
    import contextlib
    import hashlib
    import importlib
    import importlib.util
    import json
    import os
    from pathlib import Path
    import sys
    import tempfile
    import zlib

    os.umask(0o077)
    report = {"status": "failed", "step": "modules"}
    try:
        with tempfile.TemporaryDirectory() as folder, open(os.devnull, "w") as sink, \
                contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            for name, (digest, data) in pack.items():
                raw = zlib.decompress(base64.b64decode(data, validate=True))
                if hashlib.sha256(raw).hexdigest() != digest or name in sys.modules:
                    raise ValueError("source")
                (Path(folder) / (name + ".py")).write_bytes(raw)
            sys.path.insert(0, folder)
            try:
                for name, (digest, _) in pack.items():
                    path = Path(folder) / (name + ".py")
                    if Path(importlib.util.find_spec(name).origin) != path:
                        raise ValueError("shadowed")
                    importlib.import_module(name)
                    if Path(importlib.util.find_spec(name).origin) != path or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
                        raise ValueError("changed")
                entry(report, *args)
                report.update(status="ok", step="complete")
            finally:
                sys.path.pop(0)
    except (Exception, SystemExit) as error:
        report.update(status="failed", error="staging-check-failed")
        if type(error) is RuntimeError and len(error.args) == 1 and type(error.args[0]) is int:
            report["httpStatus"] = error.args[0]
    print(json.dumps(report, separators=(",", ":")))
    raise SystemExit(int(report["status"] != "ok"))


def _worker(report, lane, check, recheck):
    from base64 import b64decode, b64encode
    from contextlib import closing, contextmanager, nullcontext, redirect_stdout
    from hashlib import sha256
    from http.client import HTTPSConnection
    from io import StringIO
    import json
    import os
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    import re
    import sys

    import origin_art_worker
    import pet_artist
    import sticker_worker

    preflight = os.environ.get("WRITTEN_TEST_CHECK", "0")
    if preflight not in ("0", "1") or (preflight == "1" and lane != "pet"):
        raise ValueError("preflight")
    check = check or preflight == "1"
    report.update(step="configuration", lane=lane, check=check, calls=[])
    project = "cijwovvfnudkphjhlvxs"
    host = project + ".supabase.co"
    url = "https://" + host
    if os.environ.setdefault("SUPABASE_URL", url).rstrip("/") != url:
        raise ValueError("project")
    db = conninfo_to_dict(os.environ["WRITTEN_DATABASE_URL"])
    if (db["host"] != "aws-0-us-east-1.pooler.supabase.com" or db.get("port", "5432") != "5432"
            or db["user"] != "written_phone_" + lane + "." + project or db.get("dbname", "postgres") != "postgres"
            or not db.get("password") or "hostaddr" in db or "service" in db):
        raise ValueError("database")
    os.environ["WRITTEN_DATABASE_URL"] = make_conninfo(
        host=db["host"], port=5432, user=db["user"], password=db["password"],
        dbname="postgres", sslrootcert="/app/aws/ingestion/supabase-ca.pem")

    @contextmanager
    def broker():
        report["step"] = "broker-auth"
        identity = json.loads(os.environ.pop("WRITTEN_TEST_BROKER"))
        headers = {"apikey": identity["key"], "Content-Type": "application/json"}
        with closing(HTTPSConnection(host, timeout=20)) as conn:
            conn.request("POST", "/auth/v1/token?grant_type=password", json.dumps(
                dict(email=identity["email"], password=identity["password"])), headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise RuntimeError(response.status)
                token = json.loads(response.read(65536))["access_token"]
        if not re.fullmatch(r"[-\w]+\.[-\w]+\.[-\w]+", token, re.ASCII):
            raise ValueError("session")
        auth = {"Authorization": "Bearer " + token}
        try:
            class Archive(HTTPSConnection):
                def request(self, method, path, body=None, headers=None):
                    if self.host != host or self.port != 443 or method != "POST" or path != "/functions/v1/pet-archive":
                        raise ValueError("archive")
                    return super().request(method, path, body, headers | auth)

            sticker_worker.HTTPSConnection = Archive
            yield
        finally:
            sticker_worker.HTTPSConnection = HTTPSConnection
            with closing(HTTPSConnection(host, timeout=20)) as conn:
                conn.request("POST", "/auth/v1/logout?scope=local", b"", headers | auth)
                with conn.getresponse() as response:
                    if response.status // 100 != 2:
                        raise RuntimeError(response.status)
            report["brokerSignedOut"] = True

    def deny(*args, **kwargs):
        raise RuntimeError("provider-disabled")

    origin_art_worker.HTTPSConnection = deny
    origin_art_worker.Illustrator._post = deny
    os.environ["WRITTEN_ORIGIN_API_KEY"] = "bundled-only"
    post = pet_artist.PetArtist._post
    if recheck:
        render = pet_artist.PetArtist.render

        def same_photo(self, description, portrait, verify):
            if not portrait or sha256(portrait).hexdigest() != "596aa1e7cb875eb79f437e310381d26b338a81c2da23439704a73c4651e8c4bb":
                raise ValueError("source")
            report["photoSHA256"] = sha256(portrait).hexdigest()
            return render(self, description, portrait, verify)

        pet_artist.PetArtist.render = same_photo

    def reject_photograph(self, path, payload, verify):
        from copy import deepcopy
        from io import BytesIO
        from PIL import Image
        negative = deepcopy(payload)
        text, full, small, source = negative["input"][0]["content"]
        full["image_url"] = source["image_url"]
        with Image.open(BytesIO(b64decode(full["image_url"].split(",", 1)[1]))) as photo:
            photo.thumbnail((112,112))
            small["image_url"] = pet_artist._url(pet_artist._png(photo))
        r = post(self, path, negative, verify)
        text, = [p["text"] for msg in r["output"] if msg["type"] == "message"
                 for p in msg["content"] if p["type"] == "output_text"]
        verdict = json.loads(text)
        if r["status"] != "completed" or verdict["watercolor"] is not False or verdict["abstract_style"] is not False:
            raise ValueError("negative-control")
        report["photoRejectedAsArt"] = True

    def limited(self, path, payload, verify):
        n = len(report["calls"])
        if lane != "pet" or check or n >= 3:
            deny()
        if n == 1:
            if path != "/v1/images/edits" or payload["n"] != 1 or len(payload["images"]) != 1:
                deny()
        elif (path != "/v1/responses" or payload.get("tools")
              or payload["text"]["format"]["name"] != ("pet_source" if n == 0 else "pet_review")):
            deny()
        stage = ("screen", "paint", "review")[n]
        report["calls"].append("saved-paint" if recheck and stage == "paint" else stage)
        if recheck and stage == "paint":
            verify()
            with psycopg.connect(os.environ["WRITTEN_DATABASE_URL"], prepare_threshold=None,
                                 connect_timeout=12, gssencmode="disable", sslmode="verify-full") as sample:
                raw, = sample.execute("select written_phone.saved_control()").fetchone()
            if not raw or sha256(raw).hexdigest() != "d9ccbfc95e7ca86986e1981e77609cca3e2bfe27b835d814a621c585755d18d1":
                raise ValueError("control")
            result = {"data":[{"b64_json":b64encode(raw).decode("ascii")}]}
        else:
            if recheck and stage == "review":
                reject_photograph(self, path, payload, verify)
            result = post(self, path, payload, verify)
        if stage == "paint":
            item, = result["data"]
            raw = b64decode(item["b64_json"], validate=True)
            report["step"] = "retain"
            with psycopg.connect(os.environ["WRITTEN_DATABASE_URL"], prepare_threshold=None,
                                 connect_timeout=12, gssencmode="disable", sslmode="verify-full") as sample:
                if sample.execute("select written_phone.save_sample(%s)", (raw,)).fetchone() != (True,):
                    raise ValueError("sample")
            report["previewSHA256"] = sha256(raw).hexdigest()
            report["step"] = "worker"
        else:
            fields = (("visual_facts_only", "one_pet", "usable_reference", "no_people_or_products")
                      if stage == "screen" else ("likeness", "clean_cutout", "watercolor",
                                                "abstract_style", "readable_at_small_size"))
            text, = [p["text"] for msg in result["output"] if msg["type"] == "message"
                     for p in msg["content"] if p["type"] == "output_text"]
            checks = json.loads(text)
            report[stage + "Checks"] = {f: checks[f] for f in fields if type(checks.get(f)) is bool}
        return result

    pet_artist.PetArtist._post = limited
    sys.argv = ["sticker_worker.py", lane] + (["--check"] if check else ["--drain", "1"])
    output = StringIO()
    with broker() if lane == "pet" else nullcontext(), redirect_stdout(output):
        report["step"] = "worker"
        sticker_worker.main()
    if not check:
        result = json.loads(output.getvalue())
        if result["queue"] != lane or result["closed"] not in (0, 1):
            raise ValueError("worker")
        report["closed"] = result["closed"]


def _client(report):
    from contextlib import closing
    from hashlib import sha256
    from http.client import HTTPSConnection
    import json
    import os
    import phone_test

    report["step"] = "fixture-photo"
    settings = json.loads(os.environ.pop("WRITTEN_TEST_CONFIG"))
    with closing(HTTPSConnection("raw.githubusercontent.com", timeout=25)) as conn:
        conn.request("GET", "/scikit-image/scikit-image/v0.25.2/skimage/data/chelsea.png")
        with conn.getresponse() as response:
            if response.status != 200:
                raise RuntimeError(response.status)
            photo = response.read(8 * 1024 * 1024 + 1)
    if sha256(photo).hexdigest() != "596aa1e7cb875eb79f437e310381d26b338a81c2da23439704a73c4651e8c4bb":
        raise ValueError("fixture")
    phone_test.run(report, settings, photo)


def _command(entry, modules, *args):
    code = inspect.getsource(_launch) + "\n" + inspect.getsource(entry)
    code += f"\n_launch({_package(modules)!r}, {entry.__name__}, *{args!r})\n"
    compile(code, "<staging>", "exec")
    return code


def worker(lane, check=False, *, recheck=False):
    if type(recheck) is not bool or (recheck and (lane != "pet" or check)):
        raise ValueError("A stored painting requires the hosted pet review")
    if type(check) is not bool or lane not in ("origin", "pet") or (check and lane != "pet"):
        raise ValueError("Expected an artwork lane or a pet access check")
    return _command(_worker, ("pet_reference", "pet_artist", "origin_art_worker", "sticker_worker"), lane, check, recheck)


def client():
    return _command(_client, ("phone_test",))
