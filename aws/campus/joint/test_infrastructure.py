"""Only render templates. No AWS access or fixture secrets."""
import json
import unittest
from aws.campus.joint import infrastructure as infra

ACCOUNT = "123456789012"
TAG = "ffee0099"
VPC = "vpc-" + "a"*17
BASE = f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:written/staging/"
SECRETS = {lane: BASE+f"joint-{TAG}/{lane}-aB1234" for lane in ("profile","pet","origin","client","artclock")}
SECRETS.update(anon=BASE+"profile/anon-fEdCba", clock=BASE+"profile/dispatch-"+TAG+"-123456",
               origin_artist=BASE+"origin-AbC123",pet_artist=BASE+"pet-dEf456")


class Task(unittest.TestCase):
    def test_profiles(self):
        doc = infra.task(ACCOUNT,TAG,VPC,"profile",SECRETS)
        self.assertNotIn("bedrock:Invoke",json.dumps(doc))
        job, = doc["Resources"]["Task"]["Properties"]["ContainerDefinitions"]
        command, = job["Command"]
        self.assertIn("written_unified",command)
        self.assertIn("joint-profile-archive",command)
        self.assertNotIn("written_profile_replay",command)
        self.assertIn("written_joint_profile_job",command)
        self.assertTrue(job["Image"].endswith(infra.PROFILE_IMAGE))
        with self.assertRaises(ValueError):
            infra.task(ACCOUNT,TAG,VPC,"profile",SECRETS,live=True)
        client = infra.task(ACCOUNT,TAG,VPC,"client",SECRETS)
        self.assertNotIn("TaskRoleArn",client["Resources"]["Task"]["Properties"])
        self.assertNotIn("DATABASE",json.dumps(client))

    def test_illustrator_isolation(self):
        for k in ("pet","origin"):
            other="pet" if k=="origin" else "origin"
            for live in [False,True]:
                doc=infra.task(ACCOUNT,TAG,VPC,k,SECRETS,live=live)
                raw=json.dumps(doc)
                self.assertNotIn(SECRETS[other+"_artist"],raw)
                self.assertEqual(SECRETS[k+"_artist"] in raw,live)
                self.assertNotIn("TaskRoleArn",raw)
                self.assertLess(len(raw),51000)
                self.assertNotIn(SECRETS["profile"],raw)
                self.assertNotIn(SECRETS["client"],raw)
                self.assertIn(SECRETS[k],raw)
            with self.assertRaises(ValueError):
                infra.task(ACCOUNT,TAG,VPC,k,dict(SECRETS,**{k:SECRETS[other]}))

    def test_restricted_schedules(self):
        role=f"arn:aws:iam::{ACCOUNT}:role/"
        service=f"arn:aws:ecs:us-east-1:{ACCOUNT}:"
        tasks={k:dict(Job=service+"task-definition/"+k+":9",Pull=role+k) for k in ("pet","origin")}
        tasks["profile"]=dict(Task=service+"task-definition/profile:1",ExecutionRole=role+"pull",TaskRole=role+"role")
        for lane,route in (("profile","profile"),("art","sticker")):
            doc=infra.launcher(ACCOUNT,TAG,service+"cluster/staging","sg-"+"a"*17,
                ["subnet-"+c*17 for c in "ab"],tasks,lane,SECRETS)
            res=doc["Resources"]
            self.assertEqual(res["Heartbeat"]["Properties"]["State"],"DISABLED")
            code=res["Tick"]["Properties"]["Code"]["ZipFile"]
            self.assertIn(f"/rpc/written_joint_{route}_dispatch",code)
            self.assertNotIn(SECRETS["client"],json.dumps(doc))
            compile(code,"index.py","exec")
