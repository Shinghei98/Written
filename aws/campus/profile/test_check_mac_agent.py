"""No access to launchd or the user's own agent needed."""
from pathlib import Path
import plistlib
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import check_mac_agent as agent


class AgentCheck(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.plist = self.root / "test.plist"
        self.service = CompletedProcess([], 0, stdout=str(self.root / "tools/internal_testers.py"))

    def test_unknown_state_is_not_retirement(self):
        result = CompletedProcess([], 1, stderr="operation not permitted")
        self.assertEqual(agent.inspect_agent(self.plist, result), "launchd state unknown")
        result.stderr = f'Could not find service "{agent.LABEL}" in domain for user gui: 501'
        self.assertEqual(agent.inspect_agent(self.plist, result), "user launch agent absent")
        self.plist.touch()
        self.assertEqual(agent.inspect_agent(self.plist, result), "launch agent remains installed")

    def test_loaded_supervisor_requires_restart_even_with_matching_sources(self):
        (self.root / "tools").mkdir()
        for name in ("internal_testers.py", "personality_worker.py"):
            (self.root / "tools" / name).write_bytes((agent.TOOLS / name).read_bytes())
        config = dict(Label=agent.LABEL, WorkingDirectory=str(self.root),
                      ProgramArguments=["python", "-u", self.service.stdout, "private", "--watch"])
        self.plist.write_bytes(plistlib.dumps(config))
        self.assertIn("verify controlled restart", agent.inspect_agent(self.plist, self.service))
        (self.root / "tools/personality_worker.py").write_text("old")
        self.assertIn("differs", agent.inspect_agent(self.plist, self.service))
        pair = {name: agent.sha256((self.root / "tools" / name).read_bytes()).hexdigest()
                for name in agent.routes.ORIGINAL}
        with patch.object(agent.routes, "ROUTED", pair):
            self.assertIn("0547 route guards match", agent.inspect_agent(self.plist, self.service))
        self.service.stdout = "/old/tools/internal_testers.py"
        self.assertIn("stale", agent.inspect_agent(self.plist, self.service))

    def test_preparation_never_updates_installed_files_or_accepts_unreviewed_pairs(self):
        installed, out = self.root / "installed", self.root / "out"
        (installed / "tools").mkdir(parents=True)
        source = b"legacy = True"
        routed = b"route_guard = True"
        for name in agent.routes.ORIGINAL:
            (installed / "tools" / name).write_bytes(source)
        with self.assertRaises(ValueError):
            agent.routes.prepare(installed, out)
        before = {k: agent.sha256(source).hexdigest() for k in agent.routes.ORIGINAL}
        after = {k: agent.sha256(routed).hexdigest() for k in agent.routes.ROUTED}
        with patch.object(agent.routes, "ORIGINAL", before), patch.object(agent.routes, "git", return_value=routed):
            with self.assertRaises(ValueError):
                agent.routes.prepare(installed, out)
            self.assertFalse(out.exists())
            with patch.object(agent.routes, "ROUTED", after):
                with self.assertRaises(ValueError):
                    agent.routes.prepare(installed, installed / "other")
                agent.routes.prepare(installed, out)
                with self.assertRaises(FileExistsError):
                    agent.routes.prepare(installed, out)
        for name in before:
            self.assertEqual((installed / "tools" / name).read_bytes(), source)
            self.assertEqual((out / name).read_bytes(), routed)
