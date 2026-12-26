"""No live calls. Mock the AWS and PostgreSQL transports, use psycopg's DSN and SQL code."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
import sys
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from psycopg import Connection, pq
from psycopg.conninfo import make_conninfo

import pair_workers as p

ACCOUNT = "123456789012"
ADMIN = make_conninfo(host=p.POOLER, port=5432, user="postgres." + p.PROJECT,
                      dbname="postgres", password="admin-fixture")
PASSWORDS = {role: "fixture-" + role for role in p.SECRETS}


class Pairing(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("network")))
        self.aws = Mock()
        self.enterContext(patch.dict(sys.modules, {"boto3": self.aws}))
        self.secrets = self.aws.client.return_value.get_secret_value
        self.data = {}
        for role, name in p.SECRETS.items():
            arn = "arn:aws:secretsmanager:us-east-1:" + ACCOUNT + ":secret:" + name
            value = PASSWORDS[role]
            if role != "written_profile_job":
                value = make_conninfo(user=role+"."+p.PROJECT, password=value, host=p.POOLER, port=6543,
                                      dbname="postgres", sslmode="verify-full", sslrootcert="/app/" + p.SUPABASE_CA)
            self.data[arn] = dict(Name=name, ARN=arn+"-123Abc", SecretString=value, VersionStages=["AWSCURRENT"])
        self.secrets.side_effect = lambda SecretId, VersionStage: self.data[SecretId]
        self.connect = self.enterContext(patch.object(p.psycopg, "connect", autospec=True))
        self.db = MagicMock(spec=Connection)
        self.connect.return_value.__enter__.return_value = self.db
        self.db.pgconn = Mock(spec=pq.PGconn)
        self.encrypt = self.db.pgconn.encrypt_password
        self.encrypt.return_value = b"SCRAM-SHA-256$fixture-verifier"
        self.ready = dict.fromkeys(p.CHECKS, True)
        self.snapshot = self.db.execute.return_value.fetchone
        self.snapshot.return_value = self.ready

    def test_three_fixed_secrets_one_disabled_transaction_and_no_plaintext_sql(self):
        p.pair(ACCOUNT, ADMIN)
        self.assertEqual([c.kwargs["SecretId"] for c in self.secrets.call_args_list], list(self.data))
        self.assertTrue(all(c.kwargs["VersionStage"] == "AWSCURRENT" for c in self.secrets.call_args_list))
        self.assertEqual(self.aws.method_calls[0].args, ("secretsmanager",))
        self.connect.assert_called_once()
        self.assertEqual(self.connect.call_args.kwargs["sslmode"], "verify-full")
        self.assertEqual(self.connect.call_args.kwargs["sslrootcert"], str(p.CA))
        self.assertEqual(self.snapshot.call_count, 2)
        self.assertEqual([c.args for c in self.encrypt.call_args_list],
                         [(password.encode(), role.encode(), b"scram-sha-256") for role, password in PASSWORDS.items()])
        ddl = [c.args[0].as_string() for c in self.db.execute.call_args_list if not isinstance(c.args[0], str)]
        expected = """alter role "{}" nologin password 'SCRAM-SHA-256$fixture-verifier'"""
        self.assertEqual(ddl, [expected.format(role) for role in PASSWORDS])
        for password in PASSWORDS.values():
            self.assertNotIn(password, str(self.db.execute.call_args_list))
        self.connect.return_value.__exit__.assert_called_once_with(None, None, None)

    def test_pilot_only_without_dsn_overrides(self):
        direct = make_conninfo(host="db."+p.PROJECT+".supabase.co", dbname="postgres",
                               user="postgres", password="fixture")
        self.assertEqual(p.admin_target(direct)["sslmode"], "verify-full")
        for override in [dict(user="postgres.other"),dict(hostaddr="127.0.0.1"),dict(port=6000),
                         dict(host="other.invalid"),dict(dbname="other")]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                p.pair(ACCOUNT, make_conninfo(ADMIN, **override))
        self.aws.client.assert_not_called()
        self.connect.assert_not_called()

    def test_wrong_artwork_secret_never_reaches_database(self):
        pet = list(self.data.values())[1]
        for override in [dict(sslmode="require"),dict(user="written_origin."+p.PROJECT),
                         dict(hostaddr="127.0.0.1"),dict(host="other.invalid"),dict(port=5432),
                         dict(sslrootcert="system"),dict(password=PASSWORDS["written_origin"])]:
            altered = make_conninfo(pet["SecretString"], **override)
            with self.subTest(override=override), patch.dict(pet, SecretString=altered), self.assertRaises(ValueError):
                p.pair(ACCOUNT, ADMIN)
        with patch.dict(pet, ARN=pet["ARN"].replace(ACCOUNT, "000000000000")), self.assertRaises(ValueError):
            p.pair(ACCOUNT, ADMIN)
        self.connect.assert_not_called()

    def test_any_missing_or_false_gate_blocks_all_writes(self):
        for bad in [{}, dict(self.ready, profile_closed=False), dict(self.ready, artwork_idle=None)]:
            self.snapshot.return_value = bad
            with self.assertRaises(RuntimeError):
                p.pair(ACCOUNT, ADMIN)
        self.encrypt.assert_not_called()

    def test_gate_drift_rolls_back_and_operator_output_is_redacted(self):
        self.snapshot.side_effect = [self.ready, dict(self.ready, profile_closed=False)]
        with self.assertRaises(RuntimeError):
            p.pair(ACCOUNT, ADMIN)
        self.assertEqual(self.encrypt.call_count, 3)
        self.assertIs(self.connect.return_value.__exit__.call_args.args[0], RuntimeError)
        self.secrets.side_effect = RuntimeError("sensitive " + ADMIN)
        out = StringIO()
        with patch.object(sys, "argv", ["pair_workers.py", "--account", ACCOUNT]), \
                patch.dict(os.environ, WRITTEN_PILOT_ADMIN_DSN=ADMIN), \
                patch.object(p.logging, "disable"), redirect_stdout(out), redirect_stderr(out):
            message = p.main()
        self.assertIn("unconfirmed", message)
        self.assertNotIn("sensitive", message)
        self.assertEqual(out.getvalue(), "")
