#!/bin/bash
# Mocked transport only. Optional --set PATH --device UDID runs inside that simulator.
set -euo pipefail
exec bash "$(dirname "$0")/run_private_sol_interview.sh" --mock "$@"
