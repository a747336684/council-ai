"""Tests for the L5 blueprint contract layer.

Covers: typed artifact schemas + payload registry, AgentInvocation envelope,
GLOBAL_PROTOCOL_v1 composition, and the tolerant free-text -> BaseArtifact
parser (extract / validate / repair / never-raise fallback).

These are pure-logic tests (no network, no config): the parser and schemas do
not import app.core.config, so they run without pydantic_settings.
"""

from __future__ import annotations

import pytest

from app.prompts import artifact_parser as ap
from app.prompts.protocol_v1 import (
    GLOBAL_PROTOCOL_V1,
    compose_system_v1,
    compose_with_invocation,
)
from app.prompts.role_prompts import (
    BLUEPRINT_PROMPTS,
    BLUEPRINT_TO_ROLE,
    JUDGE_PANEL,
    ROLE_ARTIFACT_TYPE,
    blueprint_prompt_for_role,
)
from app.schemas.artifacts import (
    PAYLOAD_MODELS,
    ArtifactStatus,
    BaseArtifact,
    BlueprintArtifactType,
    RouterDecisionPayload,
    validate_payload,
)
from app.schemas.invocation import build_invocation


# --------------------------------------------------------------------------- #
# Typed artifacts + payload registry
# --------------------------------------------------------------------------- #


def test_all_13_artifact_types_have_payload_models():
    assert len(BlueprintArtifactType) == 13
    for t in BlueprintArtifactType:
        assert t.value in PAYLOAD_MODELS, f"missing payload model for {t.value}"
    assert len(PAYLOAD_MODELS) == 13


def test_router_decision_payload_validates_and_rejects_bad_enum():
    good = {
        "task_class": "architecture",
        "difficulty": "high",
        "risk_level": "medium",
        "recommended_mode": "expert",
    }
    model = validate_payload("router_decision", good)
    assert isinstance(model, RouterDecisionPayload)
    assert model.needs_critic is True  # default retained

    with pytest.raises(Exception):
        validate_payload("router_decision", {**good, "recommended_mode": "expert_council"})


def test_validate_payload_unknown_type_raises():
    with pytest.raises(ValueError):
        validate_payload("not_a_real_type", {})


def test_base_artifact_defaults():
    art = BaseArtifact(
        artifact_id="a1", run_id="r1", node_id="n1", role_id="planner",
        artifact_type="plan_dag", created_at="2026-07-16T00:00:00+00:00",
    )
    assert art.status == ArtifactStatus.ok
    assert art.confidence.score == 0.5
    assert art.claims == [] and art.failure is None


# --------------------------------------------------------------------------- #
# Invocation envelope + protocol composition
# --------------------------------------------------------------------------- #


def test_build_invocation_and_prompt_json():
    inv = build_invocation(
        run_id="run_1", node_id="node_1", role_id="expert_a",
        role_name="General Expert A", artifact_type_required="expert_candidate",
        mode="balanced", stage="solving", user_request="How do I X?",
    )
    assert inv.output_contract.required_artifact_type == "expert_candidate"
    assert inv.node.role_id == "expert_a"
    js = inv.to_prompt_json()
    assert "expert_candidate" in js and "run_1" in js


def test_compose_system_v1_and_messages():
    sys = compose_system_v1("ROLE BODY HERE")
    assert GLOBAL_PROTOCOL_V1.strip()[:40] in sys
    assert "ROLE BODY HERE" in sys

    inv = build_invocation(
        run_id="r", node_id="n", role_id="judge", role_name="Judge",
        artifact_type_required="judge_report", mode="expert", stage="judging",
        user_request="q",
    )
    msgs = compose_with_invocation("JUDGE BODY", inv)
    assert msgs[0]["role"] == "system" and msgs[1]["role"] == "user"
    assert "judge_report" in msgs[1]["content"]


# --------------------------------------------------------------------------- #
# 16 role prompts + mapping
# --------------------------------------------------------------------------- #


def test_17_blueprint_prompts_present_and_nonempty():
    assert len(BLUEPRINT_PROMPTS) == 17
    for rid, text in BLUEPRINT_PROMPTS.items():
        assert text.strip(), f"empty prompt for {rid}"
        assert "artifact of type" in text, f"{rid} missing output contract line"


def test_blueprint_to_role_covers_registry_roles():
    # Every mapped registry role has an artifact type declared.
    for reg_id in set(BLUEPRINT_TO_ROLE.values()):
        assert reg_id in ROLE_ARTIFACT_TYPE


def test_judge_panel_has_two_distinct_prompts():
    assert len(JUDGE_PANEL) == 2
    assert JUDGE_PANEL[0] != JUDGE_PANEL[1]
    assert blueprint_prompt_for_role("judge", judge_index=0) == JUDGE_PANEL[0]
    assert blueprint_prompt_for_role("judge", judge_index=1) == JUDGE_PANEL[1]


def test_blueprint_prompt_for_registry_role():
    assert "Chief Reasoning Expert" in blueprint_prompt_for_role("chief_reasoner")
    assert "Synthesizer" in blueprint_prompt_for_role("synthesizer")
    assert "Verifier" in blueprint_prompt_for_role("verifier")


# --------------------------------------------------------------------------- #
# Tolerant artifact parser
# --------------------------------------------------------------------------- #

_PARSE_KW = dict(
    run_id="r", node_id="n", role_id="router",
    artifact_type="router_decision", artifact_id="a1",
)


def test_extract_plain_json():
    obj = ap.extract_json_object('{"a": 1, "b": [2, 3]}')
    assert obj == {"a": 1, "b": [2, 3]}


def test_extract_from_fenced_block_with_prose():
    text = 'Sure, here it is:\n```json\n{"x": "y"}\n```\nHope that helps!'
    assert ap.extract_json_object(text) == {"x": "y"}


def test_extract_balanced_object_ignores_braces_in_strings():
    text = 'noise {"s": "a } b { c", "n": 1} trailing'
    assert ap.extract_json_object(text) == {"s": "a } b { c", "n": 1}


def test_extract_none_on_garbage():
    assert ap.extract_json_object("no json here") is None
    assert ap.extract_json_object("") is None
    assert ap.extract_json_object(None) is None


def test_parse_valid_artifact_fills_base_fields():
    text = (
        '{"artifact_type": "router_decision", "summary": "routed", '
        '"payload": {"task_class": "qa", "difficulty": "low", '
        '"risk_level": "low", "recommended_mode": "balanced"}}'
    )
    art, err = ap.parse_artifact(text, **_PARSE_KW)
    assert err is None
    assert isinstance(art, BaseArtifact)
    assert art.artifact_id == "a1" and art.run_id == "r"
    assert art.status == ArtifactStatus.ok
    assert art.payload["task_class"] == "qa"


def test_parse_no_json_returns_failed_fallback():
    art, err = ap.parse_artifact("totally free text", **_PARSE_KW)
    assert err is not None
    assert isinstance(art, BaseArtifact)
    assert art.status == ArtifactStatus.failed
    assert art.failure is not None


def test_parse_no_json_without_fallback_returns_none():
    art, err = ap.parse_artifact("free text", **_PARSE_KW, fallback_on_error=False)
    assert art is None and err is not None


def test_parse_payload_mismatch_still_returns_artifact_with_error():
    # Valid JSON + valid BaseArtifact, but payload violates the typed schema.
    text = (
        '{"artifact_type": "router_decision", '
        '"payload": {"task_class": "NONSENSE", "difficulty": "low", '
        '"risk_level": "low", "recommended_mode": "balanced"}}'
    )
    art, err = ap.parse_artifact(text, **_PARSE_KW)
    assert isinstance(art, BaseArtifact)
    assert err is not None and "payload schema mismatch" in err


def test_build_repair_message_mentions_type_and_error():
    msg = ap.build_repair_message("judge_report", "payload schema mismatch", "bad output")
    assert "judge_report" in msg and "payload schema mismatch" in msg
    assert "bad output" in msg
