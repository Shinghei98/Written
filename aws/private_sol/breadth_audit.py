"""Audit the private full-discovery trial offline, including all reachable votes."""
import argparse
import os
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import breadth_run
from consolidation_audit import audit_trial, encode


def audit(partial=False):
    # Test both the closed graph and the same graph after the compact
    # inventory is expanded from the frozen reply. No live transport.
    with patch("socket.socket.connect",side_effect=AssertionError("No network in replay")):
        return audit_trial(breadth_run,breadth_run.DEST,partial)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial",action="store_true")
    os.umask(0o077)
    print(encode(audit(parser.parse_args().partial)))
