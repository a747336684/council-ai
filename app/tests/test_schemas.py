"""Contract tests: every core Schema validates its JSON example and round-trips."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.schemas import Artifact, ModelProfile, Run, SSEEvent, TaskNode

_EXAMPLES = Path(__file__).resolve().parent / "examples"

_CASES = [
    ("run.json", Run),
    ("task_node.json", TaskNode),
    ("artifact.json", Artifact),
    ("model_profile.json", ModelProfile),
    ("sse_event.json", SSEEvent),
]


@pytest.mark.parametrize("filename,model", _CASES)
def test_example_validates_and_round_trips(filename: str, model: type) -> None:
    raw = json.loads((_EXAMPLES / filename).read_text(encoding="utf-8"))
    obj = model.model_validate(raw)
    # Round-trip through JSON must not raise and must preserve validation.
    dumped = obj.model_dump_json()
    reparsed = model.model_validate_json(dumped)
    assert reparsed == obj


def test_run_rejects_non_positive_request_limit() -> None:
    raw = json.loads((_EXAMPLES / "run.json").read_text(encoding="utf-8"))
    raw["request_limit"] = 0
    with pytest.raises(ValueError):
        Run.model_validate(raw)


def test_run_rejects_unknown_mode() -> None:
    raw = json.loads((_EXAMPLES / "run.json").read_text(encoding="utf-8"))
    raw["mode"] = "quick"  # removed in Local Edition
    with pytest.raises(ValueError):
        Run.model_validate(raw)
