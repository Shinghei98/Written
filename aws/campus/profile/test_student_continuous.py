"""Offline lifecycle on the same empty PGlite fixture as test_student_session."""
import json
import os
import subprocess
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import student_session as session


class Continuous(TestCase):
    @skipUnless(os.getenv("WRITTEN_PGLITE") and os.getenv("WRITTEN_STUDENT_FIXTURE"),
                "set local PGlite module and unpopulated application tar")
    def test_retired_activation_dispatch_and_budget(self):
        target = dict(project=session.dispatcher.PILOT_PROJECT, pool_id=str(uuid4()),
                      max_active=1, max_minutes=60)
        # Only the Apple upload check is stubbed in this database test.
        with patch.object(session, "verify_upload"):
            fixtures = dict(event=target["pool_id"], dry=session.continuous(target, None),
                            activate=session.continuous(target, None, apply=True),
                            wrong=session.continuous(target | dict(pool_id=str(uuid4())), None, apply=True))
        subprocess.run(["node", "aws/campus/profile/test_student_continuous.mjs"],
                       input=json.dumps(fixtures), text=True, cwd=session.HERE.parents[2],
                       timeout=125, check=True)
