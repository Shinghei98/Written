"""Exercise the offline release check using synthetic deployment identifiers."""
import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import check_closed_release as release


class CheckRelease(unittest.TestCase):
    def setUp(self):
        self.review = release.read(release.HERE / "minimal-verified.json")
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        self.start = self.review["build"]["started"]
        account = "111122223333"
        for lane, render in release.RENDERERS.items():
            report = self.review["scans"][lane]
            prefix = f"arn:aws:secretsmanager:us-east-1:{account}:secret:written/pilot/{lane}/"
            keys = (["password", "anon", "dispatch"] if lane == "profile"
                    else ["pet/database", "pet/artist", "origin/database", "origin/artist", "dispatch"])
            secrets = {k.replace("/", "_"): prefix + k + "-Test12" for k in keys}
            repo = "written-campus-pilot/" + lane
            image = f"{account}.dkr.ecr.us-east-1.amazonaws.com/{repo}@" + report["digest"]
            metadata = dict(account=account, project=release.release_profile.PILOT_PROJECT, image=image,
                            vpc="vpc-" + "a"*17, subnets=["subnet-" + d*17 for d in "12"], secrets=secrets)
            self.write(lane, metadata)
            self.write(lane + "-closed", render(**metadata))
            self.write(lane + "-scan", dict(report["ecrResponse"], repositoryName=repo, registryId=account))

    def write(self, name, data):
        (self.directory / (name + ".json")).write_text(json.dumps(data))

    def test_changed_source_or_checker_requires_review(self):
        # ZIP bytes can vary across build environments. Never replace reviewed
        # hashes in response to a mismatch or silently skip an archive.
        payload = {name+".zip": name.encode() for name in ("profile", "stickers", "source")}
        review = copy.deepcopy(self.review)
        review["sourceZipSHA256"] = release.sha256(payload["source.zip"]).hexdigest()
        for lane, data in review["scans"].items():
            data["contextZipSHA256"] = release.sha256(payload[lane+".zip"]).hexdigest()
        with patch.object(release.pack_pilot, "packages", return_value=payload):
            self.assertTrue(release.source_matches(review))
            for name in payload:
                with patch.dict(payload, {name: b"changed"}):
                    self.assertFalse(release.source_matches(review))
            review["verificationSHA256"]["worker_root.py"] = "0" * 64
            self.assertFalse(release.source_matches(review))

    def test_scan_and_template_are_independent_requirements(self):
        def checks():
            with patch.object(release, "source_matches", return_value=True):
                return release.check_files(self.review, self.directory, self.directory, self.start)
        self.assertTrue(all(checks().values()))
        self.assertIsNone(release.check_files(self.review, self.directory)["profile_destination_scan"])
        bad = release.read(self.directory / "profile-closed.json")
        bad["Resources"]["Heartbeat"]["Properties"]["State"] = "ENABLED"
        self.write("profile-closed", bad)
        scan = release.read(self.directory / "stickers-scan.json")
        self.write("stickers-scan", dict(scan, registryId="999999999999"))
        self.assertEqual({k for k, v in checks().items() if not v},
                         {"profile_closed_template", "stickers_destination_scan"})
        meta = release.read(self.directory / "profile.json")
        meta["image"] = meta["image"].split("@")[0] + "@sha256:" + "0"*64
        self.write("profile", meta)
        self.write("profile-closed", release.release_profile.render(**meta))
        self.assertTrue(checks()["profile_closed_template"])
        self.assertFalse(checks()["profile_reviewed_image"])
        self.write("profile", dict(meta, armed=True))
        with self.assertRaises(TypeError):
            checks()

    def test_reviewed_rebuild_replaces_only_digests_and_still_needs_both_scans(self):
        destination = {"sourceZipSHA256": self.review["sourceZipSHA256"], "scans": {}}
        for lane, render in release.RENDERERS.items():
            digest = "sha256:" + release.sha256(lane.encode()).hexdigest()
            context = self.review["scans"][lane]["contextZipSHA256"]
            destination["scans"][lane] = dict(digest=digest, contextZipSHA256=context)
            meta = release.read(self.directory / (lane + ".json"))
            meta["image"] = meta["image"].split("@")[0] + "@" + digest
            self.write(lane, meta)
            self.write(lane + "-closed", render(**meta))
            scan = release.read(self.directory / (lane + "-scan.json"))
            scan["imageId"]["imageDigest"] = digest
            self.write(lane + "-scan", scan)

        def run(data):
            with patch.object(release, "source_matches", return_value=True) as source:
                result = release.check_files(self.review, self.directory, self.directory, self.start,
                                             destination=data)
                source.assert_called_once_with(self.review)
                return result
        self.assertFalse(run(None)["stickers_reviewed_image"])
        self.assertTrue(all(run(destination).values()))
        for change in (dict(sourceZipSHA256="0"*64), dict(verificationSHA256={}), dict(scans={})):
            with self.assertRaises(ValueError):
                run(dict(destination, **change))
        for change in (dict(contextZipSHA256="a"*64), dict(digest="latest"), dict(pushedDigest="old"),
                       dict(digest=destination["scans"]["stickers"]["digest"]),
                       dict(digest=self.review["scans"]["stickers"]["digest"])):
            with patch.dict(destination["scans"]["profile"], change), self.assertRaises(ValueError):
                run(destination)
        scan["imageScanStatus"]["status"] = "IN_PROGRESS"
        self.write(lane + "-scan", scan)
        self.assertFalse(run(destination)[lane + "_destination_scan"])
