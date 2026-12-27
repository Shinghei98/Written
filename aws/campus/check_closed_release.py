"""Check local worker sources, disabled templates and destination scans, without AWS access.

No paths, identifiers, credentials or embedded environment details are printed.
The result applies to the supplied files, never to a running installation.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

import check_worker_scans
import pack_pilot

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE / "profile"), str(HERE / "dispatch")]
try:
    import release_profile
    import release_stickers
finally:
    del sys.path[:2]


RENDERERS = {"profile": release_profile.render, "stickers": release_stickers.render}
CHECKERS = ("worker_components.py", "worker_root.py", "native_inventory.py", "rebuild_images.py")


def source_matches(review):
    """Compare all three deterministic archives and the tools used by the isolated builder."""
    archives = pack_pilot.packages()
    expected = {"source.zip": review["sourceZipSHA256"]}
    for lane in RENDERERS:
        expected[lane + ".zip"] = review["scans"][lane]["contextZipSHA256"]
    return ({name: sha256(data).hexdigest() for name, data in archives.items()} == expected
            and {name: sha256((HERE / name).read_bytes()).hexdigest() for name in CHECKERS}
            == review["verificationSHA256"])


def read(path):
    return json.loads(path.read_text())


def reviewed_digests(review, destination):
    """A reviewed rebuild can replace manifests, never its trusted source baseline."""
    if destination is None:
        return {lane: review["scans"][lane]["digest"] for lane in RENDERERS}
    if (destination["sourceZipSHA256"] != review["sourceZipSHA256"]
            or destination.get("verificationSHA256", review["verificationSHA256"]) != review["verificationSHA256"]
            or set(destination["scans"]) != set(RENDERERS)):
        raise ValueError("destination source mismatch")
    result = {}
    for lane, original in review["scans"].items():
        row = destination["scans"][lane]
        digest = row["digest"]
        if (row["contextZipSHA256"] != original["contextZipSHA256"]
                or not re.fullmatch("sha256:[a-f0-9]{64}", digest)
                or row.get("pushedDigest", digest) != digest
                or any(v["digest"] == digest for k, v in review["scans"].items() if k != lane)
                or digest in result.values()):
            raise ValueError("destination image mismatch")
        result[lane] = digest
    return result


def check_files(review, deploy, scans=None, since=None, *, destination=None):
    # Reuse the closed renderers. A saved template that adds permissions or
    # flips a schedule must fail even when every container image is correct.
    digests = reviewed_digests(review, destination)
    checks = {"reviewed_source": source_matches(review)}
    account = None
    for lane, render in RENDERERS.items():
        meta = read(deploy / (lane + ".json"))
        if account is None:
            account = meta["account"]
        if account != meta["account"]:
            raise ValueError("different accounts")
        expected = render(**meta, armed=False, shared_pool=False)
        actual = read(deploy / (lane + "-closed.json"))
        checks[lane + "_closed_template"] = actual == expected
        digest = digests[lane]
        checks[lane + "_reviewed_image"] = meta["image"].endswith("@" + digest)
        if scans is None:
            checks[lane + "_destination_scan"] = None
            continue
        scan = read(scans / (lane + "-scan.json"))
        try:
            check_worker_scans.check_scan(scan, "written-campus-pilot/" + lane, digest, since)
            checks[lane + "_destination_scan"] = scan["registryId"] == account
        except (TypeError, ValueError, KeyError):
            checks[lane + "_destination_scan"] = False
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--deploy", type=Path, required=True, help="Private metadata and closed templates")
    parser.add_argument("--scans", type=Path, help="Private directory containing both pilot scan responses")
    parser.add_argument("--since", help="Review start timestamp with zone")
    parser.add_argument("--reviewed-destination", type=Path,
                        help="Independently reviewed digest pair for the same source ZIPs")
    args = parser.parse_args()
    if (args.scans is None) != (args.since is None):
        parser.error("provide --scans and --since together")
    try:
        result = check_files(read(HERE / "minimal-verified.json"), args.deploy, args.scans, args.since,
                             destination=read(args.reviewed_destination) if args.reviewed_destination else None)
    except (OSError, TypeError, ValueError, KeyError, SyntaxError):
        parser.error("invalid source, deployment metadata or evidence file")
    print(json.dumps(result, sort_keys=True))
    return 0 if all(result.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
