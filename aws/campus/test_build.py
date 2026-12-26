"""Offline checks for the disposable CodeBuild project. No SDK, AWS account or Docker needed."""
import json
import subprocess
import unittest

import build
import stacks


ACCOUNT = "123456789012"
REPOS = {key: stacks.registry(ACCOUNT, key) for key in stacks.IMAGES}
TAG = "stage-0123456789abcdef"


class Build(unittest.TestCase):
    def setUp(self):
        self.doc = build.template(ACCOUNT, REPOS, TAG)
        self.resources = self.doc["Resources"]
        self.project = self.resources["Project"]["Properties"]

    def test_only_expected_repositories_and_tags_reach_shell(self):
        for bad in ("latest", TAG.upper(), TAG[:-1], TAG + "a", TAG + "\ndocker push other"):
            with self.assertRaises(ValueError):
                build.template(ACCOUNT, REPOS, bad)
        for bad in ({}, dict(REPOS, other="x"), dict(REPOS, art=REPOS["inference"]),
                    dict(REPOS, art=REPOS["art"] + "; echo x"),
                    dict(REPOS, art=REPOS["art"].replace("us-east-1", "us-west-1"))):
            with self.assertRaises(ValueError):
                build.template(ACCOUNT, bad, TAG)
        with self.assertRaises(ValueError):
            build.template("999999999999", REPOS, TAG)

    def test_encoded_input_is_verified_before_extraction(self):
        digest = "0123456789abcdef" * 4
        for encoded in [(digest, 0), (digest, 33), ("f" * 64, 5), (digest + " ", 5)]:
            with self.assertRaises(ValueError):
                build.template(ACCOUNT, REPOS, TAG, encoded=encoded)
        resources = build.template(ACCOUNT, REPOS, TAG, encoded=(digest, 5))["Resources"]
        spec = resources["Project"]["Properties"]["Source"]
        self.assertEqual(spec["Type"], "NO_SOURCE")
        commands = json.loads(spec["BuildSpec"])["phases"]["build"]["commands"]
        script = "\n".join(commands)
        self.assertEqual(script.count("aws s3api get-object"), 5)
        self.assertIn(digest + "  source.zip", script)
        self.assertLess(script.index("sha256sum -c -"), script.index("unzip"))
        self.assertLess(script.index("unzip"), script.index("docker build"))
        role = resources["BuildRole"]["Properties"]["Policies"][0]
        self.assertEqual(role["PolicyDocument"]["Statement"][1]["Resource"],
                         [{"Fn::Sub": "${Bucket.Arn}/context/part" + str(i)} for i in range(5)])

    def test_temporary_private_resources(self):
        self.assertEqual(set(self.resources), {"Bucket", "Transport", "BuildLogs", "BuildRole", "Project"})
        self.assertEqual(self.doc["Outputs"], {key: {"Value": stacks.ref(key)} for key in ("Bucket", "Project")})
        bucket = self.resources["Bucket"]["Properties"]
        self.assertEqual(bucket["PublicAccessBlockConfiguration"], dict(
            BlockPublicAcls=True, BlockPublicPolicy=True, IgnorePublicAcls=True, RestrictPublicBuckets=True))
        self.assertEqual(bucket["LifecycleConfiguration"]["Rules"], [dict(Status="Enabled", ExpirationInDays=1)])
        rule, = bucket["BucketEncryption"]["ServerSideEncryptionConfiguration"]
        self.assertEqual(rule["ServerSideEncryptionByDefault"], {"SSEAlgorithm": "AES256"})
        self.assertNotIn("VersioningConfiguration", bucket)
        transport = self.resources["Transport"]["Properties"]
        self.assertEqual(transport["Bucket"], stacks.ref("Bucket"))
        deny, = transport["PolicyDocument"]["Statement"]
        self.assertEqual(deny, dict(Effect="Deny", Principal="*", Action="s3:*",
            Resource=[stacks.att("Bucket"), {"Fn::Sub": "${Bucket.Arn}/*"}],
            Condition={"Bool": {"aws:SecureTransport": "false"}}))
        self.assertEqual(self.project["Source"]["Location"], {"Fn::Sub": "${Bucket}/source.zip"})
        self.assertEqual(self.project["Visibility"], "PRIVATE")
        self.assertFalse(self.project["BadgeEnabled"])
        self.assertNotIn("Triggers", self.project)
        self.assertNotIn("EnvironmentVariables", self.project["Environment"])
        self.assertEqual(self.project["Artifacts"], {"Type": "NO_ARTIFACTS"})
        self.assertEqual(self.project["ConcurrentBuildLimit"], 1)
        self.assertEqual(self.project["TimeoutInMinutes"], 20)
        self.assertEqual(self.project["LogsConfig"]["CloudWatchLogs"]["GroupName"], stacks.ref("BuildLogs"))

    def test_build_role_cannot_run_tasks_or_read_provider_keys(self):
        role = self.resources["BuildRole"]["Properties"]
        self.assertEqual(self.project["ServiceRole"], stacks.att("BuildRole"))
        trust, = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trust["Principal"], {"Service": "codebuild.amazonaws.com"})
        self.assertEqual(trust["Action"], "sts:AssumeRole")
        arn = f"arn:aws:codebuild:us-east-1:{ACCOUNT}:project/{self.project['Name']}"
        self.assertEqual(trust["Condition"], {"StringEquals": {"aws:SourceAccount": ACCOUNT},
                                              "ArnEquals": {"aws:SourceArn": arn}})
        policy, = role["Policies"]
        acl, source, logs, login, push = policy["PolicyDocument"]["Statement"]
        self.assertEqual(acl, stacks.allow(["s3:GetBucketAcl", "s3:GetBucketLocation"], stacks.att("Bucket")))
        self.assertEqual(source, stacks.allow(["s3:GetObject", "s3:GetObjectVersion"],
                                              {"Fn::Sub": "${Bucket.Arn}/source.zip"}))
        self.assertEqual(logs, stacks.allow(["logs:CreateLogStream", "logs:PutLogEvents"], stacks.att("BuildLogs")))
        self.assertEqual(login, stacks.allow("ecr:GetAuthorizationToken", "*",
                                             Condition={"StringEquals": {"aws:RequestedRegion": "us-east-1"}}))
        self.assertEqual(push["Resource"], [
            f"arn:aws:ecr:us-east-1:{ACCOUNT}:repository/{uri.split('/', 1)[1]}" for uri in REPOS.values()])
        self.assertEqual(set(push["Action"]), {"ecr:BatchCheckLayerAvailability", "ecr:InitiateLayerUpload",
            "ecr:UploadLayerPart", "ecr:CompleteLayerUpload", "ecr:BatchGetImage", "ecr:PutImage"})

    def test_run_buildspec_with_only_shell_stubs(self):
        spec = json.loads(self.project["Source"]["BuildSpec"])
        self.assertEqual(spec["env"]["shell"], "bash")
        stubs = """
aws() {
    case "$1" in
        sts) echo "$TEST_ACCOUNT" ;;
        ecr) echo dummy ;;
        *) exit 1 ;;
    esac
}
docker() {
    echo "$*"
    case "$1" in
        login) read -r token && test "$token" = dummy ;;
        build) test "$DOCKER_BUILDKIT" = 1 && [[ "$*" != *"$FAIL_PATH"* ]] ;;
        push) return 0 ;;
        *) exit 1 ;;
    esac
}
"""
        script = stubs + "\n".join(spec["phases"]["build"]["commands"])
        def exercise(account=ACCOUNT, region="us-east-1", fail="missing"):
            env = dict(PATH="/nonexistent", TEST_ACCOUNT=account, AWS_REGION=region, FAIL_PATH=fail)
            return subprocess.run(["/bin/bash", "-c", script], env=env, capture_output=True, text=True)

        ok = exercise()
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertEqual(ok.stdout.splitlines(), [
            f"build --platform linux/amd64 -f aws/campus/inference/Dockerfile -t {REPOS['inference']}:{TAG} .",
            f"build --platform linux/amd64 -f aws/stickers/Dockerfile -t {REPOS['art']}:{TAG} .",
            f"login --username AWS --password-stdin {REPOS['art'].split('/')[0]}",
            f"push {REPOS['inference']}:{TAG}", f"push {REPOS['art']}:{TAG}",
        ])
        for result in (exercise(account="000000000000"), exercise(region="us-east-2"),
                       exercise(fail="aws/stickers/"), exercise(fail="aws/campus/")):
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("login", result.stdout)
            self.assertNotIn("push", result.stdout)
