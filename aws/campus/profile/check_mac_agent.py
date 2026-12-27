"""Read only the current Mac's Written launch agent. Never load, unload or restart it."""
import json
from hashlib import sha256
import os
from pathlib import Path
import plistlib
import subprocess
import sys

import prepare_mac_routes as routes


LABEL = "com.written.private-sol"
TOOLS = Path(__file__).resolve().parents[3] / "tools"


def inspect_agent(plist, service):
    if service.returncode:
        # Permission errors or a missing GUI session cannot establish retirement.
        if f'Could not find service "{LABEL}" in domain' not in service.stderr:
            return "launchd state unknown"
        try:
            plist.lstat()
        except FileNotFoundError:
            return "user launch agent absent"
        return "launch agent remains installed"
    if not plist.is_file():
        return "loaded agent without matching plist"
    with plist.open("rb") as handle:
        config = plistlib.load(handle)
    script = Path(config["WorkingDirectory"]) / "tools" / "internal_testers.py"
    if (config["Label"] != LABEL or not script.is_absolute()
            or config["ProgramArguments"][2] != str(script)
            or str(script) not in {line.strip() for line in service.stdout.splitlines()}):
        return "unexpected or stale launch configuration"
    pair = {name: sha256((script.parent / name).read_bytes()).hexdigest() for name in routes.ORIGINAL}
    if pair == routes.ROUTED:
        return "0547 route guards match, verify controlled restart and route exclusion"
    if pair != {name: sha256((TOOLS / name).read_bytes()).hexdigest() for name in routes.ORIGINAL}:
        return "supervisor differs from route-aware sources"
    # The current process could predate a file replacement. Never equate
    # identical on-disk files with proof of the code loaded in memory.
    return "matching files, verify controlled restart and route exclusion"


def main():
    try:
        service = subprocess.run(["/bin/launchctl", "print", f"gui/{os.getuid()}/{LABEL}"],
                                 text=True, capture_output=True, timeout=10)
        result = inspect_agent(Path.home() / "Library/LaunchAgents" / (LABEL + ".plist"), service)
    except (OSError, KeyError, TypeError, IndexError, ValueError, plistlib.InvalidFileException,
            subprocess.TimeoutExpired):
        result = "launch agent state unknown"
    print(json.dumps({"mac_supervisor": result}))
    return 0 if result == "user launch agent absent" else 1


if __name__ == "__main__":
    sys.exit(main())
