"""Local fixture runner and executable adapter for synthesis comparisons."""

from __future__ import annotations

import json
import subprocess
from datetime import date
from pathlib import Path

from .graph import OntologyGraph
from .models import CoverageState
from .profile_inference import (
    PreparedRecord,
    ProfileConnection,
    deterministic_synthesis,
    infer_profile,
)


_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_FIXTURE = _ROOT / "fixtures" / "profile_inference" / "early_feedback.json"


def load_fixture(path: Path) -> tuple[list[PreparedRecord], dict[str, ProfileConnection]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload["mode"] != "fixture":
        raise ValueError("profile-demo requires a synthetic fixture")
    connections = {}
    for key, values in payload["connections"].items():
        connections[key] = ProfileConnection(
            **{**values, "coverage": CoverageState(values["coverage"])}
        )
    records = []
    for values in payload["records"]:
        dates = {key: date.fromisoformat(values[key]) if values.get(key) else None
                 for key in ("observed_on", "through")}
        records.append(PreparedRecord(**{**values, **dates}))
    return records, connections


def run_profile_demo(
    fixture: Path = DEFAULT_FIXTURE,
    *,
    command: Path | None = None,
    model_name: str = "deterministic",
) -> dict:
    records, connections = load_fixture(fixture)
    graph = OntologyGraph.from_seed_dir(_ROOT / "ontology")

    def execute_model(request: dict) -> object:
        try:
            result = subprocess.run(
                [str(command.resolve())], input=json.dumps(request, ensure_ascii=False),
                encoding="utf-8", capture_output=True, timeout=45, check=True,
            )
            return json.loads(result.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("the synthesis command failed or returned invalid JSON") from None

    if command is None:
        return infer_profile(records, connections, graph, mode="fixture")
    return infer_profile(
        records, connections, graph, mode="fixture", model=execute_model, model_name=model_name
    )
