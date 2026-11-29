#!/bin/zsh
# The two CI checks that kept failing, run locally in seconds — before a push.
#
#   ./tools/ci/check_before_push.sh
#
# 1. The iOS envelope contract: every vault-bound writer's data types, sources
#    and `extra` keys are mapped; legacy-only writers stay out of the vault.
# 2. Reviewed-seam drift: a change to one of the reviewed Swift/SQL files must
#    be recorded in semantic/integration/written_repository_baseline.json
#    (`accepted_drift_sha256`, with a reason) — the digest to record is printed.
#
# Uses only the system python3 (3.9 is enough); the full suite needs 3.11+ and
# runs in CI.
set -euo pipefail
cd "$(dirname "$0")/../.."
rc=0

echo "== envelope contract"
WRITTEN_REPOSITORY_PATH="$PWD" python3 -m unittest -q semantic/tests/test_ios_envelope_contract.py 2>&1 | tail -3 || rc=1

echo "== reviewed-seam drift"
python3 -I - <<'PY' || rc=1
import hashlib, json, pathlib, sys
m = json.load(open("semantic/integration/written_repository_baseline.json"))
v = m["repository_verification"]
bad = 0
for path, digest in v["verified_files_sha256"].items():
    actual = hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()
    if actual in (digest, v.get("accepted_drift_sha256", {}).get(path, {}).get("sha256")):
        continue
    bad += 1
    print(f"  DRIFT {path}\n    record in accepted_drift_sha256: {actual} (with a reason)")
print("  ok" if not bad else f"  {bad} unrecorded")
sys.exit(1 if bad else 0)
PY

exit $rc
