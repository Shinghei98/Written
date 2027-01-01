"""Local verification of checksum gating and build-role scope. No external services."""
from base64 import b64encode
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

import build_profile


ACCOUNT = "123456789012"
DIGEST = "abcde123" * 8


class ProfileBuild(unittest.TestCase):
    def test_isolated_student_build(self):
        doc = build_profile.template(ACCOUNT,DIGEST,1,student_sol=True)
        self.assertIn("written-campus-student/profile:profile-"+DIGEST, doc["Outputs"]["Image"]["Value"])
        self.assertNotRegex(json.dumps(doc), r"written-campus-(staging|pilot)|bedrock:|secretsmanager:|ecs:RunTask")
        commands = json.loads(doc["Resources"]["Project"]["Properties"]["Source"]["BuildSpec"])["phases"]["build"]["commands"]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "aws/campus/profile"
            path.mkdir(parents=True)
            digest = "sha256:" + "a"*64
            recipe = ("FROM python:pinned@" + digest + " AS stage\n")*2 + "FROM scratch\n"
            (path / "Dockerfile").write_text(recipe)
            (path / "Dockerfile.dockerignore").write_text("**")
            steps = commands[commands.index("export DOCKER_BUILDKIT=1")+1:-4]
            subprocess.run(["bash","-ec","\n".join(steps)],cwd=root,env=dict(tmp=tmp, PATH=os.defpath),check=True)
            self.assertEqual((root / "Student.Dockerfile").read_text(), recipe.replace(
                "FROM python:", "FROM public.ecr.aws/docker/library/python:"))
            self.assertEqual((root / "Student.Dockerfile.dockerignore").read_text(),"**")
            self.assertEqual((path / "Dockerfile").read_text(), recipe)

    def test_restrict_target_and_source(self):
        doc = build_profile.template(ACCOUNT, DIGEST, 3)
        resources = doc["Resources"]
        self.assertEqual(set(resources), {"BuildLogs", "BuildRole", "Project", "Bucket", "Transport"})
        self.assertEqual(set(doc["Outputs"]), {"Bucket", "Project", "Image"})
        image = doc["Outputs"]["Image"]["Value"]
        self.assertEqual(image, ACCOUNT + ".dkr.ecr.us-east-1.amazonaws.com/written-campus-staging/inference:profile-" + DIGEST)
        role = resources["BuildRole"]["Properties"]
        statements = role["Policies"][0]["PolicyDocument"]["Statement"]
        push, = [s for s in statements if "ecr:PutImage" in s["Action"]]
        self.assertEqual(push["Resource"], [
            f"arn:aws:ecr:us-east-1:{ACCOUNT}:repository/written-campus-staging/inference"])
        reads, = [s for s in statements if s["Action"] == "s3:GetObject"]
        self.assertEqual(reads["Resource"], [{"Fn::Sub": "${Bucket.Arn}/context/part" + str(i)} for i in range(3)])
        self.assertNotRegex(json.dumps(role), r"secretsmanager:|bedrock:|ecs:RunTask|iam:PassRole|s3:PutObject")
        project = resources["Project"]["Properties"]
        self.assertEqual(project["Source"]["Type"], "NO_SOURCE")
        self.assertEqual(project["ConcurrentBuildLimit"], 1)
        self.assertEqual(project["Visibility"], "PRIVATE")
        self.assertTrue(all(resources["Bucket"]["Properties"]["PublicAccessBlockConfiguration"].values()))

    def test_reject_invalid_transport_parameters(self):
        for args in (("other", DIGEST, 2), (ACCOUNT, "z"*64, 2), (ACCOUNT, DIGEST+" ", 2),
                     (ACCOUNT, DIGEST, 0), (ACCOUNT, DIGEST, True), (ACCOUNT, DIGEST, 33)):
            with self.subTest(args=args), self.assertRaises(ValueError):
                build_profile.template(*args)

    def test_build_script_reconstructs_exact_zip_before_build_and_push(self):
        buf = BytesIO()
        with ZipFile(buf, "w") as archive:
            archive.writestr("aws/campus/profile/Dockerfile", "worker")
        digest = sha256(buf.getvalue()).hexdigest()
        encoded = b64encode(buf.getvalue())
        doc = build_profile.template(ACCOUNT, digest, 2)
        image = doc["Outputs"]["Image"]["Value"]
        spec = json.loads(doc["Resources"]["Project"]["Properties"]["Source"]["BuildSpec"])
        commands = spec["phases"]["build"]["commands"]
        self.assertEqual(commands[-1], f"docker push {image}")
        script = r"""
aws() {
    case "$1" in
      sts) echo 123456789012 ;;
      s3api) cp "$TMPDIR/$6" "${9}" ;;
      ecr) echo dummy ;;
      *) return 1 ;;
    esac
}
docker() {
    test "$(cat aws/campus/profile/Dockerfile)" = worker
    if [[ "$1" == login ]]; then cat >/dev/null; fi
    echo "$1" >> "$TMPDIR/docker-steps"
}
"""
        if not shutil.which("sha256sum", path=os.defpath):
            script += "sha256sum() { shasum -a 256 \"$@\"; }\n"
        script += "\n".join(commands)
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "context").mkdir()
            (root / "context/part0").write_bytes(encoded[:37])
            for modified in (True, False):
                chunk = encoded[37:]
                if modified:
                    chunk = (b"X" if chunk[:1] != b"X" else b"Y") + chunk[1:]
                (root / "context/part1").write_bytes(chunk)
                result = subprocess.run(["bash", "-c", script], cwd=root, capture_output=True,
                    env=dict(PATH=os.defpath, TMPDIR=str(root), SOURCE_BUCKET="local", AWS_REGION="us-east-1"))
                steps = root / "docker-steps"
                if modified:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(steps.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(steps.read_text().splitlines(), ["build", "run", "login", "push"])


if __name__ == "__main__":
    unittest.main()
