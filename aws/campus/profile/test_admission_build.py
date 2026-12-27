"""Verify the throwaway PostgreSQL rehearsal without creating cloud resources."""
import base64
import hashlib
import json
import lzma
from pathlib import Path
import re
import unittest

import admission_build


class AdmissionBuild(unittest.TestCase):
    def test_isolated_project_and_self_contained_payload(self):
        body = admission_build.render()
        self.assertLessEqual(len(body.encode()), 51200)
        resources = json.loads(body)["Resources"]
        self.assertEqual(set(resources), {"Burst", "Runner", "Logs"})
        project = resources["Burst"]["Properties"]
        self.assertEqual(project["Source"]["Type"], "NO_SOURCE")
        self.assertEqual(project["Artifacts"]["Type"], "NO_ARTIFACTS")
        self.assertFalse(project["Environment"]["PrivilegedMode"])
        self.assertEqual(project["TimeoutInMinutes"], 10)
        self.assertEqual(project["ConcurrentBuildLimit"], 1)
        role = resources["Runner"]["Properties"]
        trust, = role["AssumeRolePolicyDocument"]["Statement"]
        self.assertEqual(trust["Principal"], {"Service": "codebuild.amazonaws.com"})
        self.assertIn("project/${AWS::StackName}", trust["Condition"]["ArnEquals"]["aws:SourceArn"]["Fn::Sub"])
        policy, = role["Policies"]
        grant, = policy["PolicyDocument"]["Statement"]
        self.assertEqual(grant["Action"], ["logs:CreateLogStream", "logs:PutLogEvents"])
        self.assertEqual(grant["Resource"], {"Fn::GetAtt": ["Logs", "Arn"]})

        spec = project["Source"]["BuildSpec"]
        self.assertLessEqual(len(spec.encode()), 25600)
        command, = json.loads(spec)["phases"]["build"]["commands"]
        parts = {entry["Name"]: entry["Value"] for entry in project["Environment"]["EnvironmentVariables"]}
        prefix = re.search(r"b64decode\('([^']+)'", command)[1]
        tail = re.search(r'TAIL="([^"]+)"', command)[1]
        encoded = prefix + "".join(parts[name] for name in tail.split("$")[1:])
        raw = lzma.decompress(base64.b64decode(encoded, validate=True))
        self.assertIn(hashlib.sha256(raw).hexdigest(), command)
        script, (_, statements) = json.loads(raw)
        self.assertEqual(script, Path(admission_build.rehearsal.__file__).read_text())
        self.assertIn("create function api.request_campus_profile", statements[-3])
        self.assertIn("generate_series(1,1000)", statements[-1])
