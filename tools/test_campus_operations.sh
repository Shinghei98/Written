#!/bin/bash
# Exercise closed controls using an isolated database. No credentials or service URLs.
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=.:tools:semantic/src:aws/campus:aws/campus/inference:aws/campus/profile:aws/campus/artflow:aws/campus/integration
export AWS_EXECUTION_ENV=AWS_ECS_FARGATE AWS_REGION=us-east-1 WRITTEN_PROFILE_MODE=campus-us-sol61
py="${PYTHON:-python3}"
case "${1:-}" in
    --native)
        # Require a private local cluster and real lock contention on Linux.
        # The fixture refuses inherited PostgreSQL settings and listens only
        # on its own temporary Unix socket. Never attach to an existing server.
        candidates=(/usr/lib/postgresql/{17,16,18}/bin)
        if [[ -n "${2:-}" ]]; then candidates=("$2"); fi
        for dir in "${candidates[@]}"; do
            if [[ -x "$dir/initdb" && -x "$dir/pg_ctl" && -x "$dir/postgres" ]]; then
                bin="$dir"
                break
            fi
        done
        args=(--pg-bin "${bin:?Missing local PostgreSQL 16 or newer server tools}")
        ;;
    --pglite)
        args=(--pglite "${WRITTEN_PGLITE:?Set WRITTEN_PGLITE for the serialized smoke test}")
        ;;
    *) echo "Use --native [bin directory] or --pglite" >&2; exit 2 ;;
esac
"$py" -B aws/campus/profile/rehearse_mac_race.py "${args[@]}"
"$py" -B aws/campus/budget/race.py "${args[@]}"
"$py" -B aws/campus/recovery/pool_race.py "${args[@]}"
"$py" -B aws/campus/recovery/cohort.py "${args[@]}" --compare-spending --repeat-pairs
