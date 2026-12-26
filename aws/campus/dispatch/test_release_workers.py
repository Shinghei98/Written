"""Offline pilot task rendering with fictitious infrastructure identifiers."""
from unittest import TestCase

import release_workers as workers
import stacks_phone
from stacks import att, ref


ACCOUNT = "111111111111"
IMAGE = f"{ACCOUNT}.dkr.ecr.us-east-1.amazonaws.com/written-campus-pilot/stickers@sha256:" + "a" * 64
PREFIX = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/pilot/stickers/"
SECRETS = {f"{lane}_{kind}": f"{PREFIX}{lane}/{kind}-AbC123"
           for lane in ("pet", "origin") for kind in ("database", "artist")}
TARGET = dict(account=ACCOUNT, project=workers.PILOT_PROJECT, vpc="vpc-" + "1" * 17, image=IMAGE, secrets=SECRETS)


class PilotWorkers(TestCase):
    def test_only_bounded_tasks_and_their_execution_resources(self):
        doc = workers.render(**TARGET)
        r = doc["Resources"]
        self.assertEqual(set(r), {"Network", "PetLogs", "PetJob", "PetPull", "OriginLogs", "OriginJob", "OriginPull"})
        self.assertEqual({v["Type"] for v in r.values()}, {
            "AWS::EC2::SecurityGroup", "AWS::Logs::LogGroup", "AWS::IAM::Role", "AWS::ECS::TaskDefinition"})
        network = r["Network"]["Properties"]
        self.assertNotIn("SecurityGroupIngress", network)
        self.assertEqual({(rule["IpProtocol"], rule["FromPort"], rule["ToPort"])
                          for rule in network["SecurityGroupEgress"]}, {("tcp", 443, 443), ("tcp", 6543, 6543)})
        for lane in ("pet", "origin"):
            job, pull = lane.title() + "Job", lane.title() + "Pull"
            self.assertEqual(doc["Outputs"][job]["Value"], ref(job))
            self.assertEqual(doc["Outputs"][pull]["Value"], att(pull))
            task = r[job]["Properties"]
            self.assertNotIn("TaskRoleArn", task)
            self.assertEqual(task["ExecutionRoleArn"], att(pull))
            container, = task["ContainerDefinitions"]
            self.assertEqual(container["Image"], IMAGE)
            self.assertEqual(container["EntryPoint"], ["python", "-B", "tools/sticker_worker.py"])
            self.assertEqual(container["Command"], [lane, "--drain", "1"])
            self.assertEqual(container["Environment"], [
                dict(Name="SUPABASE_URL", Value=f"https://{workers.PILOT_PROJECT}.supabase.co")])
            expected = {"WRITTEN_DATABASE_URL": SECRETS[lane + "_database"],
                        f"WRITTEN_{lane.upper()}_API_KEY": SECRETS[lane + "_artist"]}
            self.assertEqual({s["Name"]: s["ValueFrom"] for s in container["Secrets"]}, expected)
            policy, = r[pull]["Properties"]["Policies"]
            grants = policy["PolicyDocument"]["Statement"]
            self.assertEqual([s["Resource"] for s in grants if s["Action"] == "secretsmanager:GetSecretValue"],
                             [list(expected.values())])
            self.assertEqual([s["Action"] for s in grants if s["Resource"] == "*"], ["ecr:GetAuthorizationToken"])

    def test_reject_replay_unknown_project_and_mutable_or_foreign_images(self):
        for change in [dict(project=stacks_phone.PROJECT), dict(project="a" * 20),
                       dict(image=IMAGE.split("@")[0] + ":latest"), dict(image=IMAGE[:-1]),
                       dict(image=IMAGE.split("@")[0] + "@" + stacks_phone.DIGEST),
                       dict(image=IMAGE.replace("pilot/stickers", "staging/art")),
                       dict(image=IMAGE.replace(ACCOUNT, "2" * 12)), dict(vpc="vpc-*")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                workers.render(**dict(TARGET, **change))

    def test_reject_extra_shared_crossed_or_unscoped_credentials(self):
        arn = SECRETS["pet_artist"]
        for bad in [dict(SECRETS, dispatcher=arn), {"pet_artist": arn},
                    dict(SECRETS, origin_artist=arn), dict(SECRETS, pet_database=arn),
                    dict(SECRETS, pet_artist=arn.replace("pilot", "staging")),
                    dict(SECRETS, pet_artist=arn.replace(ACCOUNT, "2" * 12)),
                    dict(SECRETS, pet_artist=arn[:-6] + "*"), dict(SECRETS, pet_artist="raw-key")]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                workers.render(**dict(TARGET, secrets=bad))
