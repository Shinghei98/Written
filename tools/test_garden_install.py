"""Exercise the Mac installer with stand-ins. No phone or Xcode is accessed."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).with_name("install_garden_iphone.sh")
PHONE = dict(simulator=False, available=True, interface="usb",
             platform="com.apple.platform.iphoneos", modelCode="iPhone16,2",
             identifier="00000000-AAAAAAAA00000000")

STUB = r"""#!/usr/bin/env python3
import json, os, pathlib, plistlib, sys

tool = pathlib.Path(sys.argv[0]).name
args = sys.argv[1:]
with open(os.environ["LOG"], "a") as stream:
    print(json.dumps([tool] + args), file=stream)
fail = os.environ["FAIL"]
if tool == "uname":
    print("Darwin")
elif tool == "xcrun" and args[0] == "xcdevice":
    print(os.environ["DEVICES"])
elif tool == "xcodebuild":
    if fail == "build":
        sys.exit(1)
    out = pathlib.Path(args[args.index("-derivedDataPath")+1]) / "Build/Products/Debug-iphoneos/Written.app"
    out.mkdir(parents=True)
    bundle = "other.app" if fail == "bundle" else "com.written.datingapp"
    (out / "Info.plist").write_bytes(plistlib.dumps({"CFBundleIdentifier": bundle}))
    for name in ("GardenFilm.mp4", "GardenAperture.png", "GardenPlacement.json"):
        if name != fail:
            (out / name).write_bytes(b"x")
elif tool == "codesign" and fail == "signature":
    sys.exit(1)
elif tool == "xcrun" and args[:2] == ["devicectl", "device"] and fail in args:
    sys.exit(1)
"""


class Installer(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="garden test ")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for folder in ("tools", "Written.xcodeproj", "Written/Views", "bin", "temp"):
            (self.root / folder).mkdir(parents=True)
        (self.root / "Written/Views/GardenFilm.swift").touch()
        self.script = self.root / "tools" / SCRIPT.name
        shutil.copy(SCRIPT, self.script)
        for name in ("uname", "xcrun", "xcodebuild", "codesign"):
            stub = self.root / "bin" / name
            stub.write_text(STUB)
            stub.chmod(0o755)

    def invoke(self, devices, *args, fail=""):
        log = self.root / "log"
        log.write_text("")
        env = dict(os.environ, DEVICES=json.dumps(devices), FAIL=fail, LOG=str(log),
                   TMPDIR=str(self.root / "temp"), PATH=str(self.root / "bin") + os.pathsep + os.environ["PATH"])
        result = subprocess.run(["bash", str(self.script), *args], cwd=self.root, env=env,
                                capture_output=True, text=True)
        self.assertFalse(list((self.root / "temp").iterdir()))
        self.commands = [json.loads(line) for line in log.read_text().splitlines()]
        return result

    def test_one_usb_phone(self):
        result = self.invoke([PHONE, dict(PHONE, interface="network", identifier="BBBB")])
        self.assertEqual(result.returncode, 0, result.stderr)
        build, verify, install, launch = self.commands[-4:]
        self.assertEqual(build[0], "xcodebuild")
        self.assertIn("platform=iOS,id=" + PHONE["identifier"], build)
        self.assertIn("WRITTEN_INTERNAL_RECALL", " ".join(build))
        self.assertNotIn("CODE_SIGNING_ALLOWED=NO", build)
        self.assertEqual(verify[:2], ["codesign", "--verify"])
        self.assertEqual(install, ["xcrun", "devicectl", "device", "install", "app", "--device",
                                   PHONE["identifier"], verify[-1]])
        self.assertEqual(launch, ["xcrun", "devicectl", "device", "process", "launch", "--device",
                                  PHONE["identifier"], "com.written.datingapp"])

    def test_no_unambiguous_device(self):
        for devices in ([], [dict(PHONE, available=False)], [dict(PHONE, simulator=True)],
                        [dict(PHONE, modelCode="iPad16,2")], [dict(PHONE, interface="network")],
                        [PHONE, dict(PHONE, identifier="BBBB")]):
            with self.subTest(devices=devices):
                self.assertNotEqual(self.invoke(devices).returncode, 0)
                self.assertFalse(any(cmd[0] == "xcodebuild" for cmd in self.commands))

    def test_specific_target(self):
        phones = [PHONE, dict(PHONE, identifier="BBBB")]
        self.assertNotEqual(self.invoke(phones, "CCCC").returncode, 0)
        self.assertEqual(self.invoke(phones, "BBBB").returncode, 0)
        self.assertEqual(self.commands[-1][-2], "BBBB")

    def test_bad_build_never_installed(self):
        for fail in ("build", "bundle", "GardenFilm.mp4", "GardenAperture.png",
                     "GardenPlacement.json", "signature"):
            with self.subTest(fail=fail):
                self.assertNotEqual(self.invoke([PHONE], fail=fail).returncode, 0)
                self.assertFalse(any("install" in cmd for cmd in self.commands))

    def test_failed_install_never_launched(self):
        self.assertNotEqual(self.invoke([PHONE], fail="install").returncode, 0)
        self.assertIn("install", self.commands[-1])

    def test_failed_launch_distinct_from_failed_install(self):
        result = self.invoke([PHONE], fail="launch")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Installed.", result.stderr)


if __name__ == "__main__":
    unittest.main()
