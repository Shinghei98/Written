"""One hosted replay of the iOS sticker protocol with two synthetic Auth users.

Run the file or inject its source into the staging Fargate Python command.
WRITTEN_TEST_ variables: PUBLISHABLE_KEY, OWNER_EMAIL, OWNER_PASSWORD,
OTHER_EMAIL, OTHER_PASSWORD, IMPORT_ID and PHOTO (a test-only cat image path).
Optional OWNER_ID and OTHER_ID pin the Auth identities. RPC_PREFIX defaults
to written_test_ in public. Set it empty for native api functions.
Never pass production credentials, customer captures or service keys.
"""
import base64
import contextlib
import csv
from datetime import datetime, timezone
import gzip
from hashlib import sha256
from http.client import HTTPSConnection
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
import time
from uuid import UUID, uuid4

from PIL import Image

PROJECT = "cijwovvfnudkphjhlvxs"
HOST = PROJECT + ".supabase.co"
BUCKET = "raw-source-archives"
MIB = 1024 * 1024
WAIT = 330
HEADER = ("record_type,order_id,product_id,product_title,order_date,quantity,pet_id,pet_name,"
          "species,breed,birthday,age,sex,weight,weight_unit,gotcha_day,color,mixed_breed,"
          "spayed_or_neutered").split(",")


def check(value, reason):
    if not value:
        raise ValueError(reason)


def capture(photo):
    """Match RawArchive.stageActivityCSV and stagePortrait. Commit the manifest last."""
    check(0 < len(photo) <= 8 * MIB, "photo-size")
    with Image.open(BytesIO(photo), formats=["JPEG", "PNG", "WEBP"]) as image:
        check(min(image.size) >= 64 and max(image.size) <= 8192
              and image.width * image.height <= 20_000_000 and getattr(image, "n_frames", 1) == 1, "photo-format")
        mime = Image.MIME[image.format]
        image.verify()
    csv_file = StringIO()
    writer = csv.writer(csv_file)
    writer.writerow(HEADER)
    writer.writerow(["pet_profile"] + [""] * 5 + ["pet-1", "Milo", "Cat", "Domestic Shorthair"] + [""] * 9)
    run = str(uuid4()).upper()
    source = "chewy_orders"
    files = {}

    def save(name, obj):
        files[f"{source}__{run}__{name}.json.gz"] = gzip.compress(json.dumps(obj).encode(), mtime=0)

    def pages(kind, raw):
        start = len(files) + 1
        for offset in range(0, len(raw), MIB):
            part = raw[offset:offset + MIB]
            page = len(files) + 1
            save(f"page-{page}", dict(kind=kind, source=source, capture_run_id=run, page_number=page,
                 offset=offset, body_bytes=len(part), body_sha256=sha256(part).hexdigest(),
                 body_base64=base64.b64encode(part).decode()))
        return dict(bytes=len(raw), sha256=sha256(raw).hexdigest(), first_page=start, page_count=len(files)-start+1)

    original = pages("activity_csv_part", csv_file.getvalue().encode())
    portrait = pages("pet_portrait_part", photo)
    save("manifest", dict(schema="written-activity-csv-v1", source=source,
         capture_status="complete", capture_run_id=run, history_coverage="account_history",
         finished_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
         provenance="written_csv_from_chewy_account_pages", page_count=original["page_count"],
         original_file=dict(content_type="text/csv", bytes=original["bytes"], sha256=original["sha256"]),
         pet_portrait_failures=0, pet_portraits=[dict(pet_record_id=["pet", "pet-1"],
            pet_name="Milo", content_type=mime, **portrait)]))
    return files


class Session:
    def __init__(self, key, prefix, import_id):
        self.key, self.prefix, self.import_id = key, prefix, import_id
        self.token = None

    def request(self, method, path, body=None, *, headers=None, denied=False, binary=False):
        opts = {"apikey": self.key, "Cache-Control": "no-store"}
        if self.token:
            opts["Authorization"] = "Bearer " + self.token
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            opts["Content-Type"] = "application/json"
        with contextlib.closing(HTTPSConnection(HOST, timeout=20)) as conn:
            conn.request(method, path, body, opts | (headers or {}))
            response = conn.getresponse()
            data = response.read(2 * MIB + 1)
            check(len(data) <= 2 * MIB, "response-size")
            if denied:
                if response.status == 400:
                    # Storage can mask an inaccessible object as missing.
                    error = json.loads(data)
                    check(str(error.get("statusCode")) in ("403", "404")
                          or error.get("code") in ("NoSuchKey", "AccessDenied"), "unclassified-denial")
                else:
                    check(response.status in (403, 404), "storage-access")
                return
            if response.status // 100 != 2:
                raise RuntimeError(response.status)
            return data if binary else json.loads(data) if data else None

    @contextlib.contextmanager
    def login(self, env, role):
        email = env[role + "_EMAIL"]
        auth = self.request("POST", "/auth/v1/token?grant_type=password",
                            dict(email=email, password=env[role + "_PASSWORD"]))
        self.token = auth["access_token"]
        try:
            user = self.request("GET", "/auth/v1/user")
            self.uid = str(UUID(user["id"]))
            check(self.uid == auth["user"]["id"] == env.get(role + "_ID", self.uid)
                  and user["email"].casefold() == email.casefold(), "wrong-owner")
            yield self
        finally:
            self.request("POST", "/auth/v1/logout?scope=local")
            self.token = None

    def rpc(self, name, **args):
        schema = "public" if self.prefix else "api"
        rows = self.request("POST", "/rest/v1/rpc/" + self.prefix + name, args,
                            headers={"Accept-Profile": schema, "Content-Profile": schema})
        if name == "import_storage_root":
            root = rows if isinstance(rows, str) else rows[0]["value"]
            parts = root.split("/")
            check(parts[0] == self.uid and (len(parts) == 1 or
                  len(parts) == 2 and str(UUID(parts[1])) == parts[1]), "wrong-root")
            return root
        check(isinstance(rows, list) and len(rows) <= 1, "rpc-shape")
        if not rows:
            return None
        check(isinstance(rows[0]["payload"], dict), "rpc-payload")
        return rows[0]["payload"]

    def pet(self, action="status", scope=None):
        args = {"p_scope": scope} if scope else {}
        return self.rpc("pet_sticker", p_import_id=self.import_id, p_action=action, **args)

    def city(self):
        return self.rpc("personality_origin_art", p_import_id=self.import_id)


@contextlib.contextmanager
def upload(owner, other, files, report):
    root = owner.rpc("import_storage_root", p_expected_owner=owner.uid)
    paths = []
    route = "/storage/v1/object/"
    private = route + "authenticated/" + BUCKET + "/"
    try:
        for name, data in files.items():
            path = root + "/" + name
            paths.append(path)
            owner.request("POST", route + BUCKET + "/" + path, data,
                          headers={"Content-Type": "application/gzip", "x-upsert": "true"})
            check(owner.request("GET", private + path, binary=True) == data, "object-mismatch")
            other.request("GET", private + path, denied=True)
        report.update(objects=len(paths), archiveVerified=True, storageIsolated=True)
        yield
    finally:
        if paths:
            owner.request("DELETE", route + BUCKET, {"prefixes": paths})
            for path in paths:
                owner.request("GET", private + path, denied=True)
            report["archiveRemoved"] = True


def png_digest(encoded, size):
    data = base64.b64decode(encoded, validate=True)
    check(67 <= len(data) <= MIB, "sticker-size")
    with Image.open(BytesIO(data), formats=["PNG"]) as image:
        check(image.mode == "RGBA" and image.size == size and image.n_frames == 1, "sticker-format")
        image.verify()
    return sha256(data).hexdigest()


def remove(owner, scope, report):
    removed = owner.pet("remove", scope)
    state = owner.pet()
    check(removed and removed["state"] == "removed" and state and state["state"] == "removed"
          and state.get("png") is None, "pet-not-removed")
    report["petRemoved"] = True


def clear(owner, report):
    value = owner.rpc("save_memory_hometown", p_city=None, p_country=None)
    check(value["source"] == "cleared" and owner.city() is None, "city-not-cleared")
    report["cityCleared"] = True


def exercise(owner, other, report):
    report["step"] = "eligible"
    # A cold minute scheduler must refresh 0549's admission window before opt-in.
    until = time.monotonic() + 90
    state = owner.pet()
    while state is None and time.monotonic() < until:
        time.sleep(6)
        state = owner.pet()
    check(state and state["state"] == "available" and state.get("png") is None and owner.city() is None, "seed")
    scope = state["scope"]
    check(re.fullmatch("[0-9a-f]{64}", scope), "scope")
    check(other.pet() is None and other.city() is None, "wrong-owner")
    with contextlib.ExitStack() as cleanup:
        report["step"] = "opt-in"
        start = time.monotonic()
        cleanup.callback(remove, owner, scope, report)
        pet = owner.pet("request_v1", scope)
        check(pet["scope"] == scope and pet["state"] in ("pending", "ready"), "request")
        report["step"] = "save-city"
        cleanup.callback(clear, owner, report)
        place = owner.rpc("save_memory_hometown", p_city="Hong Kong", p_country="HK")
        check(place["city"] == "Hong Kong" and place["country"] == "HK" and place["source"] == "user", "save")
        report["step"] = "poll"
        while time.monotonic() - start < WAIT:
            if "petSHA256" not in report:
                pet = owner.pet()
                check(pet and pet["scope"] == scope and pet["state"] in ("pending", "ready"), "pet-state")
                if pet["state"] == "ready":
                    check(pet["basis"] == "portrait", "photo-not-used")
                    report.update(petSHA256=png_digest(pet["png"], (512, 512)), portrait=True,
                                  petSeconds=round(time.monotonic() - start, 2))
                else:
                    check(pet.get("png") is None and pet.get("basis") is None, "early-art")
            if "citySHA256" not in report:
                city = owner.city()
                check(city and city["originCity"] == "Hong Kong" and city["originCountry"] == "HK"
                      and city["originSource"] == "user", "city-state")
                if city["originArt"]:
                    report.update(citySHA256=png_digest(city["originArt"], (384, 576)),
                                  citySeconds=round(time.monotonic() - start, 2))
            if "petSHA256" in report and "citySHA256" in report:
                break
            time.sleep(6)
        else:
            raise TimeoutError()
        report["step"] = "isolation"
        check(other.pet() is None and other.pet("remove", scope) is None and other.city() is None, "leak")
        check(owner.pet() == pet and owner.city() == city, "readback")
        report.update(readback=True, accountIsolated=True, step="cleanup")


def run(report, environ, photo=None):
    report["step"] = "configuration"
    env = {k.removeprefix("WRITTEN_TEST_"): v for k, v in environ.items() if k.startswith("WRITTEN_TEST_")}
    check(env.get("PROJECT", PROJECT) == PROJECT, "project")
    prefix = env.get("RPC_PREFIX", "written_test_")
    check(prefix in ("", "written_test_"), "rpc-prefix")
    key = env["PUBLISHABLE_KEY"]
    if not key.startswith("sb_publishable_"):
        claims = json.loads(base64.urlsafe_b64decode(key.split(".")[1] + "==="))
        check(claims.get("ref") == PROJECT and claims.get("role") == "anon", "wrong-key")
    import_id = str(UUID(env["IMPORT_ID"]))
    if photo is None:
        with Path(env["PHOTO"]).open("rb") as f:
            photo = f.read(8 * MIB + 1)
    files = capture(photo)
    report["step"] = "auth"
    with Session(key, prefix, import_id).login(env, "OWNER") as owner, \
            Session(key, prefix, import_id).login(env, "OTHER") as other:
        check(owner.uid != other.uid, "same-account")
        report.update(authenticated=2, step="upload")
        with upload(owner, other, files, report):
            exercise(owner, other, report)
    report.update(step="complete", status="ok")


def main():
    report = dict(status="failed")
    try:
        run(report, os.environ)
    except Exception as exc:
        # No response bodies, requests, credentials, object paths or user IDs.
        report["error"] = type(exc).__name__
        if type(exc) is RuntimeError and len(exc.args) == 1 and type(exc.args[0]) is int:
            report["httpStatus"] = exc.args[0]
    print(json.dumps(report, separators=(",", ":")))
    return int(report["status"] != "ok")


if __name__ == "__main__":
    raise SystemExit(main())
