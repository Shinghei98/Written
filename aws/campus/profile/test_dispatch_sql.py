"""Exercise the anonymous dispatcher and restricted worker in isolated PostgreSQL."""
from unittest.mock import patch
from uuid import uuid4

import test_profile_contract as contract


def configure(sql, schema, pipeline):
    token = uuid4().hex + uuid4().hex
    sql(f"""insert into {schema}.campus_profile_dispatch(token_sha,pipeline,enabled_until,remaining)
             values(sha256(convert_to($1,'UTF8')),$2,now()+interval '1 hour',2)""", [token, pipeline])
    return token


def signal(sql, token):
    try:
        sql("set role anon")
        return sql("select public.written_profile_dispatch($1) as due", [token])[0]["due"]
    finally:
        sql("reset role")


class Dispatch(contract.ProfileFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sql((contract.HERE/"dispatch.sql").read_text())

    def setUp(self):
        super().setUp()
        self.token = configure(self.sql, "private", self.pipeline)
        self.addCleanup(self.sql, "delete from private.campus_profile_dispatch")

    def config(self):
        return self.sql("""select remaining,last_tick is not null as seen,last_signal is not null as sent
                           from private.campus_profile_dispatch""")[0]

    def age_signal(self):
        self.sql("update private.campus_profile_dispatch set last_signal=now()-interval '46 seconds'")

    def expire_lease(self):
        self.sql("update private.campus_profile_runs set expires=now()-interval '1 second' where state='running'")

    def test_dispatch_token_and_grants(self):
        for invalid in (None, "", "a"*63, "a"*65, "A"*64, "Z"*64, "a"*64+"\n", "f"*64):
            with self.subTest(token=invalid), self.assertRaisesRegex(RuntimeError, "Dispatch denied"):
                signal(self.sql, invalid)
        self.assertEqual(self.config(), dict(remaining=2, seen=False, sent=False))
        for role in ("anon", "authenticated", "service_role", "written_profile_worker"):
            with self.subTest(role=role):
                self.assertEqual(self.sql("""
                    select has_function_privilege($1,'public.written_profile_dispatch(text)','execute') as rpc,
                      has_table_privilege($1,'private.campus_profile_dispatch','select,insert,update,delete') as config,
                      has_table_privilege($1,'private.campus_profile_runs','select,insert,update,delete') as runs
                    """, [role]), [dict(rpc=role=="anon", config=False, runs=False)])
        self.assertTrue(signal(self.sql, self.token))

    def test_deduplication_and_launch_budget(self):
        self.assertTrue(signal(self.sql, self.token))
        self.assertFalse(signal(self.sql, self.token))
        self.sql("update private.campus_profile_dispatch set last_signal=now()-interval '40 seconds'")
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.config(), dict(remaining=1, seen=True, sent=True))
        self.age_signal()
        self.assertTrue(signal(self.sql, self.token))
        self.age_signal()
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.config()["remaining"], 0)
        self.assertEqual(self.state()["state"], "queued")
        for budget in (-1, 1001):
            with self.assertRaisesRegex(RuntimeError, "check constraint"):
                self.sql("update private.campus_profile_dispatch set remaining=$1", [budget])

    def test_expired_dispatch_window(self):
        self.sql("update private.campus_profile_dispatch set enabled_until=now()")
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.config(), dict(remaining=2, seen=True, sent=False))
        self.store.take()
        self.expire_lease()
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.state()["state"], "running")

    def test_expired_unsubmitted_lease_replaced_once(self):
        self.assertTrue(signal(self.sql, self.token))
        stale = self.store.take()["ticket"]
        self.age_signal()
        self.assertFalse(signal(self.sql, self.token))
        self.expire_lease()
        self.assertTrue(signal(self.sql, self.token))
        self.assertEqual(self.state(), dict(state="queued", calls=0, retired=True, done=False))
        self.assertFalse(self.store.guard(stale, "refresh"))
        self.assertFalse(self.store.guard(stale, "send"))
        complete = self.store.complete

        def publish(current, report):
            # Same fully valid publication, first presented with the retired ticket.
            self.assertNotEqual(current, stale)
            self.assertFalse(complete(stale, report))
            return complete(current, report)

        with patch.object(self.store, "complete", side_effect=publish) as finish:
            self.assertEqual(self.process()["status"], "complete")
            finish.assert_called_once()
        self.assertEqual(self.state(), dict(state="complete", calls=1, retired=True, done=True))
        self.assertEqual(self.send.call_count, 1)
        self.sql("update private.campus_profile_dispatch set remaining=1,last_signal=null")
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.config()["remaining"], 1)

    def test_submitted_expired_lease_requires_reconciliation(self):
        ticket = self.store.take()["ticket"]
        self.assertTrue(self.store.guard(ticket,"send"))
        self.expire_lease()
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.state(), dict(state="held", calls=1, retired=True, done=False))
        self.assertIsNone(self.store.take())
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.config()["remaining"], 2)

    def test_expired_admission_cannot_recover(self):
        self.store.take()
        self.expire_lease()
        self.sql("update private.campus_profile_runs set authorized_until=now()")
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.state(), dict(state="held", calls=0, retired=True, done=False))
        self.assertIsNone(self.store.take())

    def test_dispatch_ignores_other_pipeline_even_when_stale(self):
        other = contract.US if self.pipeline==contract.DEFAULT else contract.DEFAULT
        self.sql("update private.campus_profile_dispatch set pipeline=$1", [other])
        self.assertFalse(signal(self.sql, self.token))
        self.store.take()
        self.expire_lease()
        self.assertFalse(signal(self.sql, self.token))
        self.assertEqual(self.state()["state"], "running")
        self.assertEqual(self.config()["remaining"], 2)
