"""Offline checks of candidate identity, temporary access, transport, and scan gates."""
from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import pack_pilot
import rebuild_images as candidate


ACCOUNT = "123456789012"
RUN = "8a5be117"


def recipe(doc):
    project = doc["Resources"]["Project"]["Properties"]
    command, = json.loads(project["Source"]["BuildSpec"])["phases"]["build"]["commands"]
    return command


class CandidateBuild(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = pack_pilot.packages()["source.zip"]
        cls.digest = sha256(cls.source).hexdigest()

    def test_temporary_project_has_no_application_access(self):
        doc = candidate.template(ACCOUNT, self.digest, RUN)
        resources = doc["Resources"]
        self.assertEqual(set(resources), {"Bucket", "Transport", "BuildRole", "Logs", "Project",
                                          "ProfileRepo", "StickersRepo"})
        self.assertNotRegex(json.dumps(doc), "written-campus-pilot|secretsmanager:|bedrock:|ecs:|iam:PassRole")
        bucket = resources["Bucket"]["Properties"]
        self.assertTrue(all(bucket["PublicAccessBlockConfiguration"].values()))
        self.assertEqual(bucket["LifecycleConfiguration"]["Rules"][0]["ExpirationInDays"], 1)
        policy = resources["Transport"]["Properties"]["PolicyDocument"]["Statement"][0]
        self.assertEqual(policy["Effect"], "Deny")
        self.assertEqual(policy["Condition"]["Bool"]["aws:SecureTransport"], "false")
        role = resources["BuildRole"]["Properties"]
        trust, = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trust["Condition"]["StringEquals"]["aws:SourceAccount"], ACCOUNT)
        self.assertTrue(trust["Condition"]["ArnEquals"]["aws:SourceArn"]["Fn::Sub"].endswith(
            "project/${AWS::StackName}"))
        source, logs, token, images = role["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual(source["Resource"], [{"Fn::Sub": "${Bucket.Arn}/source.zip"}])
        self.assertEqual(source["Action"], "s3:GetObject")
        self.assertEqual(logs["Resource"], candidate.att("Logs"))
        self.assertEqual(token["Action"], "ecr:GetAuthorizationToken")
        self.assertEqual(images["Resource"], [candidate.att(k) for k in ("ProfileRepo", "StickersRepo")])
        for lane in candidate.WORKERS:
            repo = resources[lane.title() + "Repo"]["Properties"]
            self.assertEqual(repo["RepositoryName"], f"written-campus-staging/rebuild-{RUN}/{lane}")
            self.assertTrue(repo["EmptyOnDelete"])
            self.assertTrue(repo["ImageScanningConfiguration"]["ScanOnPush"])
            self.assertEqual(repo["ImageTagMutability"], "IMMUTABLE")
        project = resources["Project"]["Properties"]
        self.assertEqual(project["Source"]["Type"], "NO_SOURCE")
        self.assertEqual(project["ConcurrentBuildLimit"], 1)
        self.assertEqual(project["Visibility"], "PRIVATE")
        self.assertNotIn("Triggers", project)

    def test_both_builds_and_stopped_container_checks_precede_publication(self):
        for count in (None, 1, 64):
            doc = candidate.template(ACCOUNT, self.digest, RUN, count)
            self.assertLess(len(json.dumps(doc)), 51200)
            script = recipe(doc)
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
            self.assertEqual(script.count("aws s3api get-object"), count or 1)
            self.assertLess(script.index("sha256sum -c -"), script.index("unzip"))
            self.assertLess(script.index("unzip"), script.index("docker build"))
            self.assertEqual(script.count("docker build --platform linux/amd64 --pull --no-cache"), 2)
            self.assertEqual(script.count('\ndocker export "$container"'), 2)
            self.assertEqual(script.count('python3 -IB native.py'), 2)
            self.assertLess(script.rindex("native.py --check-tools"), script.index("aws ecr get-login-password"))
            self.assertLess(script.index("aws ecr get-login-password"), script.index("docker push"))
            self.assertNotRegex(script, r"docker (run|start)|aws (ecs|secretsmanager|bedrock)")
            for lane, path in candidate.WORKERS.items():
                self.assertIn(f"-f context/{lane}/{path} context/{lane}", script)
                self.assertIn(f"inspect.py --export {lane} --candidate", script)
                self.assertIn(f"native.py --check-tools --worker {lane}", script)
                self.assertIn(f"rebuild-{RUN}/{lane}:{self.digest}", script)

    def test_verify_transports_and_reject_changed_archive_before_extraction(self):
        # Stop before any Docker or AWS executable. The mock reads only test files.
        mock = """aws() {
          if [ "$1" = sts ]; then echo 123456789012; return; fi
          test "$1" = s3api && test "$2" = get-object || return 1
          cp "$FIXTURE/${!#}" "${!#}"
        }
        """
        for count in (None, 3):
            script = recipe(candidate.template(ACCOUNT, self.digest, RUN, count))
            prefix = script[:script.index("cat > inspect.py")]
            self.assertNotIn("docker build", prefix)
            prefix += """test -r context/profile/aws/campus/profile/Dockerfile
test -r context/stickers/aws/stickers/Dockerfile
echo "unpacked both workers"
"""
            with TemporaryDirectory() as tmp:
                env = dict(PATH=os.environ["PATH"], AWS_REGION="us-east-1",
                           SOURCE_BUCKET="test-only", FIXTURE=tmp)
                files = {"source.zip": self.source}
                if count:
                    data = b64encode(self.source)
                    files = {f"part{n}": data[n*len(data)//count:(n+1)*len(data)//count]
                             for n in range(count)}
                for name, payload in files.items():
                    (Path(tmp) / name).write_bytes(payload)
                run = subprocess.run(["bash"], input=mock + prefix, text=True, env=env,
                                     capture_output=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertIn("unpacked both workers", run.stdout)
                (Path(tmp) / next(iter(files))).write_bytes(b"aGVsbG8=")
                bad = subprocess.run(["bash"], input=mock + prefix, text=True, env=env,
                                     capture_output=True)
                self.assertNotEqual(bad.returncode, 0)
                self.assertNotIn("unpacked both workers", bad.stdout)

    def test_invalid_selectors(self):
        for bad in ({"run": "production"}, {"run": RUN + "\nls"}, {"account": ACCOUNT + "x"},
                    {"digest": self.digest[:-1]}, {"parts": False}, {"parts": 0}, {"parts": 65}):
            with self.assertRaises(ValueError):
                candidate.template(**({"account": ACCOUNT, "digest": self.digest, "run": RUN} | bad))


if __name__ == "__main__":
    unittest.main()
