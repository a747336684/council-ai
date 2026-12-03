"""Regression tests for BaseArtifact envelope coercion (real-run failures).

Reproduces the three live failures from run 7e2954c7 where valid JSON parsed
but strict envelope validation hard-failed:
- critic: object inside assumptions (declared list[str])
- judge:  status="complete" (not in enum)
- auditor: status="success" (not in enum)
"""

import json

from app.prompts.artifact_parser import parse_artifact
from app.schemas.artifacts import ArtifactStatus


def _parse(raw: dict, artifact_type: str):
    return parse_artifact(
        json.dumps(raw, ensure_ascii=False),
        run_id="run_x", node_id="node_x", role_id="r",
        artifact_type=artifact_type, artifact_id="art_x",
    )


def test_critic_object_in_assumptions_no_longer_fails():
    raw = {
        "status": "ok",
        "summary": "critique",
        "assumptions": [
            {"claim": "IQAir 是可靠交叉验证来源", "type": "assumption",
             "rationale": "常用来源"},
            "纯字符串假设",
        ],
        "payload": {"overall_assessment": "x", "findings": []},
    }
    art, err = _parse(raw, "critic_report")
    assert err is None, err
    assert art.status == ArtifactStatus.ok
    assert art.assumptions == ["IQAir 是可靠交叉验证来源", "纯字符串假设"]


def test_judge_status_complete_coerced_to_ok():
    raw = {"status": "complete", "summary": "judged",
           "payload": {"scores": [], "ranking": []}}
    art, err = _parse(raw, "judge_report")
    assert err is None, err
    assert art.status == ArtifactStatus.ok


def test_auditor_status_success_coerced_to_ok():
    raw = {"status": "success", "summary": "audited",
           "payload": {"verdict": "pass", "final_delivery_allowed": True}}
    art, err = _parse(raw, "audit_report")
    assert err is None, err
    assert art.status == ArtifactStatus.ok


def test_status_synonyms_map_to_each_bucket():
    cases = {
        "done": ArtifactStatus.ok, "passed": ArtifactStatus.ok,
        "degraded": ArtifactStatus.partial, "pass_with_caveats": ArtifactStatus.partial,
        "blocked": ArtifactStatus.blocked,
        "error": ArtifactStatus.failed, "fail": ArtifactStatus.failed,
        "skip": ArtifactStatus.skipped,
    }
    for raw_status, expected in cases.items():
        art, err = _parse({"status": raw_status, "payload": {}}, "critic_report")
        assert err is None, (raw_status, err)
        assert art.status == expected, (raw_status, art.status)


def test_unknown_status_defaults_ok():
    art, err = _parse({"status": "weird-unheard-of", "payload": {}}, "critic_report")
    assert err is None, err
    assert art.status == ArtifactStatus.ok


def test_claims_risks_openq_objects_and_missing_ids_survive():
    raw = {
        "status": "ok",
        "claims": [{"text": "no id here"}, "bare string claim"],
        "risks": [{"description": "some risk"}],
        "open_questions": [{"question": "q?"}],
        "payload": {},
    }
    art, err = _parse(raw, "critic_report")
    assert err is None, err
    assert len(art.claims) == 2
    assert art.claims[1] == {"text": "bare string claim"}
    assert len(art.risks) == 1 and len(art.open_questions) == 1


def test_bad_confidence_level_coerced():
    raw = {"status": "ok", "confidence": {"level": "moderate", "score": 5},
           "payload": {}}
    art, err = _parse(raw, "critic_report")
    assert err is None, err
    assert art.confidence.level.value == "medium"
    assert art.confidence.score == 1.0  # clamped from 5


def test_malformed_failure_block_coerced():
    raw = {"status": "failed", "failure": {"kind": "weird", "message": "boom"},
           "payload": {}}
    art, err = _parse(raw, "critic_report")
    assert err is None, err
    assert art.failure is not None and art.failure.kind.value == "unknown"


def test_boundary_notes_objects_stringified():
    raw = {"status": "ok", "boundary_notes": [{"note": "outside scope"}],
           "payload": {}}
    art, err = _parse(raw, "critic_report")
    assert err is None, err
    assert art.boundary_notes == ["outside scope"]
