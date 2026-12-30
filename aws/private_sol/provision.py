"""Private paired imports. Only run on a trusted operator host, never in Lambda."""
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2] / "out/private-sol-release"


def write(path, data):
    with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as f:
        f.write(data)


def seal():
    from profile_project import saved_binding
    project, credential = saved_binding()
    if not project or not credential or credential == os.environ.get("OPENAI_ADMIN_KEY"):
        raise ValueError("No project binding")
    key = ROOT / "public.der"
    key.write_bytes(base64.b64decode((ROOT / "public.b64").read_bytes().strip(), validate=True))
    process = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-encrypt", "-pubin",
        "-keyform", "DER", "-inkey", str(key), "-pkeyopt", "rsa_padding_mode:oaep",
        "-pkeyopt", "rsa_oaep_md:sha256", "-pkeyopt", "rsa_mgf1_md:sha256"],
        input=json.dumps([project,credential]).encode(), capture_output=True)
    if process.returncode or len(process.stdout) != 512:
        raise ValueError("Cannot seal the project binding")
    write(ROOT/"credential.bin", process.stdout)


def bundle(name, projections, check_screened, simulation, *, comparative=False, discovery=False,
           adaptive=False, consolidated=False, breadth=False):
    """Take pre-verified, owner-authorized projected rows, in connection order."""
    import engine
    from portfolio_review import digest, encode, check
    secret = secrets.token_urlsafe(32)
    verifier = hashlib.sha256(secret.encode()).hexdigest()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", name) or type(simulation) is not bool:
        raise ValueError("Invalid private session")
    folder = ROOT / name
    aliases = {}
    def alias(value):
        if not value:
            return None
        return aliases.setdefault(value, uuid4().hex)
    def mask(row):
        new = dict(row, id=alias(row["id"]), event=alias(row.get("event")))
        if "mirror" in row:
            new["mirror"] = mask(row["mirror"])
        return new
    stages = []
    for src, label, cards in projections:
        rows = [mask(c) for c in cards]
        stage = dict(id=src, name=label, cards=rows)
        engine.validate(stage)
        fingerprint = digest(stage)
        check(check_screened(src, rows) is True and digest(stage)==fingerprint,
              "Screening must explicitly approve this exact projection")
        stages.append(stage)
    check(2 <= len(stages) <= 100 and stages[-1]["id"] == "combined"
          and len(stages)==len({s["id"] for s in stages})
          and all(type(s["name"]) is str and 1<=len(s["name"])<=80 for s in stages))
    all_ids = [card["id"] for stage in stages for card in stage["cards"]]
    check(len(set(all_ids))==len(all_ids) and all(all_ids))
    expires = int(time.time()) + (86400 if simulation else 6*86400)
    manifest = dict(version=1, owner=str(uuid4()), expires=expires, stages=stages,
                    simulation=simulation)
    choices=(comparative,discovery,adaptive,consolidated,breadth)
    check(all(type(c) is bool for c in choices) and sum(choices)<=1)
    if any(choices):
        from comparative_selection import Revision
        manifest["selection"] = (Revision.BREADTH if breadth else
                                 Revision.CONSOLIDATED if consolidated else
                                 Revision.DECK_FIRST if adaptive else
                                 Revision.DISCOVERY if discovery else Revision.CURRENT).value
    sources = [dict(id=s["id"],name=s["name"]) for s in stages]
    revision = digest(manifest)
    state = dict(sources=sources, revision=revision, manifest=revision, expires=expires,
                 decisions=[], ticket="", status="available", costs=[], simulation=simulation)
    folder.mkdir(mode=0o700)
    write(folder/"input.json",encode(manifest).encode())
    write(folder/"state.json",encode(state).encode())
    write(folder/"token",secret.encode())
    write(folder/"prefix",verifier.encode())
    return manifest


def pair(name, api):
    if not re.fullmatch("[a-z0-9]{10}",api) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",name):
        raise ValueError("Invalid private API")
    folder = ROOT / name
    write(folder/"pairing.txt", api.encode()+b"."+(folder/"token").read_bytes()+b"\n")


if __name__=="__main__":
    import sys
    os.umask(0o077)
    if sys.argv[1:] == ["seal"]:
        seal()
    elif len(sys.argv) == 4 and sys.argv[1] == "pair":
        pair(*sys.argv[2:])
    else:
        raise SystemExit("Use seal or pair DIRECTORY API")
