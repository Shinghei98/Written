"""Render one signed-in integration step for the isolated Fargate client."""
import base64
from hashlib import sha256
import inspect
from io import BytesIO
import re
import zlib

from PIL import Image
from aws.campus.profile.replay import client as profile
from aws.campus.profile.replay.client import (
    BUCKET, FILES, Session, credentials, marker, photo, require,
)

ACTIONS = ("submit", "artwork", "verify", "cleanup")
PLACES = {"St. Louis": "US", "Hong Kong": "HK"}
PLACE = "St. Louis"
COUNTRY = PLACES[PLACE]
ROOT = "/rest/v1/rpc/written_joint_"


class App:
    def __init__(self, session, import_id):
        self.session, self.batch = session, import_id

    def profile(self, name):
        return self.session.call("POST", ROOT + "profile_" + name, {"p_import":self.batch})

    def rpc(self, name, **args):
        rows = self.session.call("POST", ROOT + name, args)
        require(isinstance(rows, list) and len(rows) <= 1)
        if rows:
            require(isinstance(rows[0]["payload"], dict))
            return rows[0]["payload"]

    def pet(self, action="status", scope=None):
        return self.rpc("pet_sticker", p_import_id=self.batch, p_action=action, p_scope=scope)

    def city(self):
        return self.rpc("personality_origin_art", p_import_id=self.batch)

    def save(self, city, country):
        return self.rpc("save_memory_hometown", p_city=city, p_country=country)


def submit(owner, other, report, uid, paths, uploads, reads):
    for path, data, mime in zip(paths, (marker(uid), photo()), ("application/json", "image/jpeg"), strict=True):
        report["step"] = "upload"
        owner.session.call("POST", uploads + "/" + path, data, mime=mime)
        report["step"] = "readback"
        require(owner.session.call("GET", reads + path, binary=True) == data)
        report["step"] = "isolation"
        other.session.call("GET", reads + path, binary=True, denied=True)
    report.update(objects=2, storageIsolated=True, step="before-import")
    require(owner.pet() is None and owner.city() is None)
    require(other.profile("request") is False)
    report.update(noPriorArt=True, step="request")
    require(owner.profile("request") is True)
    report["accepted"] = True


def receipt(review):
    require(review["ready"] is True and not review.get("unavailable"))
    chess, = [item for item in review["items"] if item.get("label") == "playing chess"]
    token = chess["receipt"]
    require(isinstance(token, str) and token)
    return sha256(token.encode()).hexdigest()


def art_state(owner, place, country, stamp):
    review = owner.profile("review")
    require(receipt(review) == stamp)
    city = owner.city()
    require(city["originCity"] == place and city["originCountry"] == country and city["originSource"] == "user")
    for key in ("originCity", "originCountry", "originSource", "originLandmark", "originArt"):
        require(review[key] == city[key])
    return city


def png_digest(encoded, size):
    raw = base64.b64decode(encoded, validate=True)
    require(67 <= len(raw) <= 1048576)
    with Image.open(BytesIO(raw), formats=["PNG"]) as image:
        require(image.size == size and image.mode == "RGBA" and image.n_frames == 1)
        image.verify()
    return sha256(raw).hexdigest()


def artwork(action, owner, other, report, place, country):
    report["step"] = "review"
    first = owner.profile("review")
    stamp = receipt(first)
    report.update(ready=True, claimReceiptSHA256=stamp, step="isolation")
    require(other.profile("review") == {"ready":False, "items":[]})
    require(other.profile("request") is False and other.pet() is None and other.city() is None)
    report.update(reviewIsolated=True, step="repeat")
    require(owner.profile("request") is True and owner.profile("review") == first)
    report.update(duplicateAccepted=True, step="pet-state")
    pet = owner.pet()
    scope = pet["scope"]
    require(re.fullmatch("[0-9a-f]{64}", scope))
    if action == "artwork":
        require(pet["state"] == "available" and pet.get("png") is None and owner.city() is None)
        report["step"] = "save-city"
        saved = owner.save(place, country)
        require(saved["source"] == "user" and saved["city"] == place and saved["country"] == country)
        art_state(owner, place, country, stamp)
        report.update(citySaved=True, step="opt-in")
        require(other.pet("request_v1", scope) is None)
        require(owner.pet()["state"] == "available")
        pet = owner.pet("request_v1", scope)
        require(pet["state"] in ("pending", "ready") and pet["scope"] == scope)
        report.update(petRequested=True, scopeIsolated=True)
        return
    report["step"] = "city"
    city = art_state(owner, place, country, stamp)
    report.update(citySHA256=png_digest(city["originArt"], (384, 576)), step="pet")
    require(pet["state"] == "ready" and pet["basis"] == "description")
    report.update(petSHA256=png_digest(pet["png"], (512, 512)), basis="description", step="reuse")
    require(other.pet("remove", scope) is None)
    require(owner.pet("request_v1", scope) == pet and owner.pet() == pet and owner.city() == city)
    require(owner.profile("review") == first)
    report.update(accountIsolated=True, stable=True, sameReport=True)


def cleanup(owner, report, paths, uploads, reads):
    report["step"] = "remove"
    pet = owner.pet()
    if pet and pet["state"] not in ("removed", "available"):
        require(owner.pet("remove", pet["scope"])["state"] == "removed")
        pet = owner.pet()
        require(pet["state"] == "removed" and pet.get("png") is None)
        report["petRemoved"] = True
    report["step"] = "clear"
    if owner.city() is not None:
        require(owner.save(None, None)["source"] == "cleared" and owner.city() is None)
        report["cityCleared"] = True
    report["step"] = "delete"
    owner.session.call("DELETE", uploads, {"prefixes":paths})
    for path in paths:
        owner.session.call("GET", reads + path, missing=True)
    report["absent"] = len(paths)


def run(action, report):
    cfg = credentials()
    uid = cfg["owner"]["id"]
    paths = [uid + "/" + name for name in FILES]
    uploads = "/storage/v1/object/" + BUCKET
    reads = "/storage/v1/object/authenticated/" + BUCKET + "/"
    report["step"] = "login"
    with Session(cfg["key"]).login(cfg["owner"]) as session:
        owner = App(session, cfg["import_id"])
        if action == "cleanup":
            cleanup(owner, report, paths, uploads, reads)
        else:
            with Session(cfg["key"]).login(cfg["other"]) as second:
                other = App(second, cfg["import_id"])
                report.update(authenticated=2)
                if action == "submit":
                    submit(owner, other, report, uid, paths, uploads, reads)
                else:
                    artwork(action, owner, other, report, PLACE, COUNTRY)
        report["step"] = "logout"


def embedded_command(action, city="St. Louis", *, tag=None):
    """Return one bounded ECS command override with no user or deployment credentials."""
    require(action in ACTIONS and city in PLACES)
    # Reuse the production-shaped replay client transport, including redacted errors.
    source, sep, _ = inspect.getsource(profile).partition("\ndef run(action, report):")
    require(sep and source.count(profile.RPC) == 1)
    source = source.replace(profile.RPC, ROOT + "profile_").replace("LIMIT = 1024**2", "LIMIT = 2 * 1024**2")
    source += f"\nROOT={ROOT!r}\nPLACE={city!r}\nCOUNTRY={PLACES[city]!r}\nACTIONS={(action,)!r}\n"
    if action == "submit":
        # Pin the exact JPEG used when installing the SQL fixture.
        source += f"_PINNED_JPEG={base64.b64encode(photo()).decode()!r}\n"
        functions = [submit]
    elif action == "cleanup":
        functions = [cleanup]
    else:
        functions = [receipt, art_state, png_digest, artwork]
    source += "\n".join(inspect.getsource(fn) for fn in [App, *functions, run, profile.main])
    if tag is not None:
        require(isinstance(tag, str) and re.fullmatch("[a-f0-9]{8}", tag))
        source = source.replace(ROOT, "/rest/v1/rpc/written_phone_" + tag + "_")
    raw = source.encode()
    payload = base64.b64encode(zlib.compress(raw, 9)).decode()
    code = ("import base64,hashlib,zlib\n"
            f"src=zlib.decompress(base64.b64decode('{payload}',validate=True))\n"
            f"if hashlib.sha256(src).hexdigest()!='{sha256(raw).hexdigest()}':raise RuntimeError('code')\n"
            "env={'__name__':'joint_client'}\n"
            "exec(compile(src,'client.py','exec'),env)\n"
            f"raise SystemExit(env['main']([{action!r}]))")
    require(len(code) <= 7400)
    return code
