"""Private breadth study tests with a synthetic two-stage import and offline transport."""
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import json
import sys

import breadth_run as driver
import breadth_audit
from test_adaptive_plan import example, fixtures
from test_sol_anchors import hint


class Study(TestCase):
    def setUp(self):
        self.enterContext(redirect_stdout(None))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError))
        self.enterContext(patch.object(sys,"path",list(sys.path)))
        path=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(driver,"BASE",path/"source"))
        self.enterContext(patch.object(driver,"DEST",path/"candidate"))
        self.enterContext(patch.object(driver.previous,"DEST",path/"second"))
        self.enterContext(patch.object(driver.adaptive,"DEST",path/"first"))
        self.enterContext(patch.object(driver.base,"size",return_value=(90,300)))
        self.source=dict(owner=str(uuid4()),simulation=True,version=1,expires=time()+3600,
                         stages=[dict(id="amazon",name="Shop",cards=fixtures()),
                                 dict(id="combined",name="Joint",cards=[hint()])])
        self.coverage=dict(amazon=dict(detail=4),combined=dict(detail=1))
        self.enterContext(patch("discovery_inputs.build",return_value=(self.source,self.coverage)))
        for prior in (driver.previous,driver.adaptive):
            prior.DEST.mkdir(mode=0o700)
            prior.put("input.json",dict(self.source,selection=prior.POLICY.value))
            prior.put("coverage.json",self.coverage)
        driver.BASE.mkdir(mode=0o700)
        for name,data in (("state",dict(simulation=True,manifest=driver.digest(self.source))),
                          ("input",self.source)):
            driver.base.save(name+".json",data,directory=driver.BASE)
        self.api=self.enterContext(patch.object(driver.anchor_reader,"call",side_effect=self.simulated))
        self.interrupt=False

    def simulated(self,prompt,schema,*,reserve,model,max_output_tokens,stream_piece,stream_status,**kwargs):
        self.assertTrue(prompt.startswith("written-breadth-1\n"))
        self.assertTrue(reserve(model=model,max_output_tokens=max_output_tokens,image_count=0,body_bytes=2000))
        data=deepcopy(driver.EMPTY)
        i=self.api.call_count-1
        if i==0:
            data["plan"].update(example()["plan"])
            data["plan"]["groups"]=[dict(target=q["target"],scope="personal",choice=0,
                members=[],why=q["why"],rival=q["rival"]) for q in data["plan"]["questions"]]
            data["inventory"]["claims"]=[dict(i=6,r="interest",v="concept focus|Porcelain",e=[1])]
        else:
            packet=json.loads(prompt.partition("Untrusted JSON data follows:\n\n")[-1])
            self.assertEqual(len(packet["testimony"]),2)
            self.assertIn("Porcelain",[c[1] for c in packet["source_leads"]])
        text=json.dumps(data)
        end=text.index(', "inventory"')
        stream_piece(text[:end])
        self.assertTrue((driver.DEST/f"ready-{i}.json").exists())
        usage=dict(input_tokens=100,output_tokens=200,cached_input_tokens=0,reasoning_tokens=10)
        if self.interrupt:
            stream_status("incomplete",usage)
            raise TimeoutError
        stream_piece(text[end:])
        stream_status("completed",usage)
        return data,usage

    def test_budget_and_exact_prior_input_binding(self):
        manifest=driver.freeze()
        self.assertEqual(driver.ceiling(driver.digest(manifest)),2)
        for invalid in (True,1.99,3.01,float("nan"),float("inf")):
            with self.assertRaises(ValueError):
                driver.authorize(manifest,invalid)
        driver.authorize(manifest,3)
        self.assertEqual(driver.ceiling(driver.digest(manifest)),3)
        self.assertEqual(driver.previous.ceiling(driver.digest(manifest)),2)
        self.assertEqual(driver.adaptive.ceiling(driver.digest(manifest)),2)
        with self.assertRaises(ValueError):
            driver.ceiling("other")
        driver.previous.put("coverage.json",{},True)
        with self.assertRaises(ValueError):
            driver.freeze()
        self.api.assert_not_called()

    def test_no_retries_and_full_branch_audit(self):
        driver.main(["check"])
        self.api.assert_not_called()
        driver.main(["submit","--authorized-ceiling","3"])
        driver.main(["submit"])
        driver.main(["replay"])
        result=breadth_audit.audit()
        self.assertEqual(result["verified"],2)
        self.assertEqual(result["stages"][0]["paths"],16)
        self.assertEqual(result["stages"][1]["earlier_votes"],2)
        self.assertEqual(result["stages"][1]["prior_claims"],6)
        self.assertEqual(self.api.call_count,2)

    def test_unsettled_response_cannot_retry_or_advance(self):
        self.interrupt=True
        with self.assertRaises(TimeoutError):
            driver.main(["submit"])
        with self.assertRaises(ValueError):
            driver.main(["submit"])
        self.assertEqual(self.api.call_count,1)
        self.assertFalse((driver.DEST/"wire.json").exists())
        self.assertFalse((driver.DEST/"hold-1.json").exists())
