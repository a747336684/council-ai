"""Blueprint typed-artifact contracts (L5).

This is the machine-facing contract layer from the architecture doc
("Council AI · 全局协议、输出 Schema 与角色提示词", Parts 3-6). Every internal
analytical role (router / planner / critic / verifier / judge / synthesizer /
auditor / coders) emits ONE artifact that inherits `BaseArtifact`; the `payload`
is validated against the role's `artifact_type`.

Why this lives alongside the older `app/schemas/artifact.py` (singular):
- `artifact.py` is the DB blackboard row used by the running L4 path.
- `artifacts.py` (this file) is the richer blueprint contract the L5 pipeline
  produces and validates. Migration of persistence happens in the pipeline
  wiring milestone; keeping them separate means L4 keeps working meanwhile.

Design choices for a free-text upstream (LLM Gateway: no JSON mode, no function
calling, sampling ignored):
- Top-level keys and enums are typed strictly (the orchestrator branches on
  them: task_class, recommended_mode, verdict, ranking, repair_request.needed).
- Deeply nested object arrays are kept as `list[dict]` / `dict` so a slightly
  off-shape model output still validates instead of hard-failing. The tolerant
  parser (app/prompts/artifact_parser.py) does the extract-validate-repair loop.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

# --------------------------------------------------------------------------- #
# Enums (Part 6)
# --------------------------------------------------------------------------- #


class BlueprintMode(str, Enum):
    balanced = "balanced"
    expert = "expert"
    expert_council = "expert_council"


class BlueprintStage(str, Enum):
    routing = "routing"
    planning = "planning"
    solving = "solving"
    critiquing = "critiquing"
    verifying = "verifying"
    judging = "judging"
    synthesizing = "synthesizing"
    auditing = "auditing"


class ArtifactStatus(str, Enum):
    ok = "ok"
    partial = "partial"
    blocked = "blocked"
    failed = "failed"
    skipped = "skipped"


class ConfidenceLevel(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"


class Importance(str, Enum):
    low = "low"
    medium = "medium"
    high = "high"
    critical = "critical"


class ClaimType(str, Enum):
    fact = "fact"
    assumption = "assumption"
    inference = "inference"
    recommendation = "recommendation"
    risk = "risk"
    unknown = "unknown"


class SupportType(str, Enum):
    provided_context = "provided_context"
    upstream_artifact = "upstream_artifact"
    reasoning = "reasoning"
    external_source = "external_source"
    none = "none"


class FailureKind(str, Enum):
    invalid_input = "invalid_input"
    missing_context = "missing_context"
    schema_error = "schema_error"
    role_boundary = "role_boundary"
    timeout = "timeout"
    tool_unavailable = "tool_unavailable"
    contradiction = "contradiction"
    unknown = "unknown"


class BlueprintArtifactType(str, Enum):
    """The 13 artifact types from Part 4."""

    router_decision = "router_decision"
    plan_dag = "plan_dag"
    expert_candidate = "expert_candidate"
    code_design = "code_design"
    code_patch = "code_patch"
    critic_report = "critic_report"
    verification_report = "verification_report"
    judge_report = "judge_report"
    synthesis_plan = "synthesis_plan"
    final_answer = "final_answer"
    audit_report = "audit_report"
    repair_request = "repair_request"
    run_summary = "run_summary"


# --------------------------------------------------------------------------- #
# Shared types (Part 3)
# --------------------------------------------------------------------------- #


class Confidence(BaseModel):
    level: ConfidenceLevel = ConfidenceLevel.medium
    score: float = Field(default=0.5, ge=0.0, le=1.0)
    reason: str = ""


class Claim(BaseModel):
    claim_id: str
    type: ClaimType
    text: str
    support: SupportType = SupportType.reasoning
    source_refs: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    importance: Importance = Importance.medium


class Risk(BaseModel):
    risk_id: str
    severity: Importance = Importance.medium
    likelihood: Literal["low", "medium", "high"] = "medium"
    description: str = ""
    trigger: str | None = None
    mitigation: str | None = None
    owner_role: str | None = None


class OpenQuestion(BaseModel):
    question_id: str
    question: str
    why_it_matters: str = ""
    blocking: bool = False
    suggested_default: str | None = None


class Failure(BaseModel):
    kind: FailureKind = FailureKind.unknown
    message: str = ""
    recoverable: bool = True
    suggested_recovery: str | None = None


class ArtifactTrace(BaseModel):
    input_artifact_ids: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)
    derived_from: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class BaseArtifact(BaseModel):
    schema_version: str = "1.0"
    artifact_id: str
    run_id: str
    node_id: str
    role_id: str
    artifact_type: str
    status: ArtifactStatus = ArtifactStatus.ok
    created_at: str
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    # Nested object arrays stay list[dict] so slightly off-shape model output
    # still validates (same tolerance rule already applied to the payloads).
    # The tolerant parser (app/prompts/artifact_parser.py) normalizes these
    # (and the status enum) BEFORE validation, so a free-text model that emits
    # e.g. status="complete" or an object inside assumptions no longer
    # hard-fails the whole node.
    claims: list[dict[str, Any]] = Field(default_factory=list)
    risks: list[dict[str, Any]] = Field(default_factory=list)
    open_questions: list[dict[str, Any]] = Field(default_factory=list)
    confidence: Confidence = Field(default_factory=Confidence)
    trace: ArtifactTrace = Field(default_factory=ArtifactTrace)
    boundary_notes: list[str] = Field(default_factory=list)
    failure: Failure | None = None


# --------------------------------------------------------------------------- #
# Role-specific payloads (Part 5)
#
# Top-level keys are typed; deep nested arrays stay list[dict] for tolerance.
# --------------------------------------------------------------------------- #


class RouterDecisionPayload(BaseModel):
    task_class: Literal[
        "qa", "writing", "coding", "debugging", "architecture",
        "research", "decision", "planning", "analysis", "mixed",
    ]
    difficulty: Literal["low", "medium", "high", "extreme"]
    risk_level: Literal["low", "medium", "high", "critical"]
    # Router no longer recommends a mode (the user always picks the mode); kept
    # optional so older router payloads still validate.
    recommended_mode: Literal["balanced", "expert"] | None = None
    expert_council_required: bool = False
    expert_council_reason: str | None = None
    needs_planning: bool = True
    needs_coding_roles: bool = False
    needs_research: bool = False
    needs_critic: bool = True
    needs_verifier: bool = False
    needs_judges: bool = True
    needs_auditor: bool = True
    suggested_roles: list[dict[str, Any]] = Field(default_factory=list)
    budget: dict[str, Any] = Field(default_factory=dict)
    routing_rationale: str = ""


class PlanDagPayload(BaseModel):
    objective: str = ""
    user_visible_goal: str = ""
    mode: Literal["balanced", "expert", "expert_council"] = "balanced"
    acceptance_criteria: list[dict[str, Any]] = Field(default_factory=list)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    dag: dict[str, Any] = Field(default_factory=dict)
    role_allocation: list[dict[str, Any]] = Field(default_factory=list)
    rubric: dict[str, Any] = Field(default_factory=dict)
    stop_conditions: list[str] = Field(default_factory=list)


class ExpertCandidatePayload(BaseModel):
    candidate_id: str | None = None
    candidate_title: str = ""
    approach_type: str = "mainstream"
    answer: str = ""
    key_points: list[str] = Field(default_factory=list)
    decision_summary: dict[str, Any] = Field(default_factory=dict)
    implementation_notes: list[str] = Field(default_factory=list)
    tradeoffs: list[dict[str, Any]] = Field(default_factory=list)
    self_critique: list[dict[str, Any]] = Field(default_factory=list)
    best_use_case: str = ""
    worst_case_failure: str = ""


class CodeDesignPayload(BaseModel):
    design_goal: str = ""
    scope: dict[str, Any] = Field(default_factory=dict)
    architecture_summary: str = ""
    files_to_create: list[dict[str, Any]] = Field(default_factory=list)
    files_to_modify: list[dict[str, Any]] = Field(default_factory=list)
    interfaces: list[dict[str, Any]] = Field(default_factory=list)
    data_model_changes: list[dict[str, Any]] = Field(default_factory=list)
    error_handling: list[Any] = Field(default_factory=list)
    concurrency_notes: list[Any] = Field(default_factory=list)
    security_notes: list[Any] = Field(default_factory=list)
    test_plan: list[dict[str, Any]] = Field(default_factory=list)
    migration_plan: list[Any] = Field(default_factory=list)
    rollback_plan: list[Any] = Field(default_factory=list)


class CodePatchPayload(BaseModel):
    patch_summary: str = ""
    changed_files: list[dict[str, Any]] = Field(default_factory=list)
    public_interfaces_changed: bool = False
    database_changed: bool = False
    config_changed: bool = False
    tests_added: list[dict[str, Any]] = Field(default_factory=list)
    manual_verification: list[Any] = Field(default_factory=list)
    known_limitations: list[Any] = Field(default_factory=list)


class CriticReportPayload(BaseModel):
    target_artifact_ids: list[str] = Field(default_factory=list)
    overall_assessment: str = ""
    findings: list[dict[str, Any]] = Field(default_factory=list)
    missing_checks: list[dict[str, Any]] = Field(default_factory=list)
    positive_notes: list[str] = Field(default_factory=list)
    repair_priority: list[dict[str, Any]] = Field(default_factory=list)


class VerificationReportPayload(BaseModel):
    target_artifact_ids: list[str] = Field(default_factory=list)
    verification_scope: list[str] = Field(default_factory=list)
    checks: list[dict[str, Any]] = Field(default_factory=list)
    failed_checks: list[Any] = Field(default_factory=list)
    uncertain_checks: list[Any] = Field(default_factory=list)
    verdict: Literal["pass", "pass_with_caveats", "fail", "inconclusive"] = "inconclusive"
    required_repairs: list[dict[str, Any]] = Field(default_factory=list)


class JudgeReportPayload(BaseModel):
    rubric_version: str = "1.0"
    anonymized_candidates: list[str] = Field(default_factory=list)
    scores: list[dict[str, Any]] = Field(default_factory=list)
    ranking: list[dict[str, Any]] = Field(default_factory=list)
    pairwise_notes: list[dict[str, Any]] = Field(default_factory=list)
    synthesis_guidance: dict[str, Any] = Field(default_factory=dict)
    judge_confidence: dict[str, Any] = Field(default_factory=dict)


class SynthesisPlanPayload(BaseModel):
    base_candidate_id: str | None = None
    selected_components: list[dict[str, Any]] = Field(default_factory=list)
    critic_issues_to_address: list[dict[str, Any]] = Field(default_factory=list)
    judge_guidance_to_follow: list[dict[str, Any]] = Field(default_factory=list)
    discarded_content: list[dict[str, Any]] = Field(default_factory=list)
    final_answer_structure: list[dict[str, Any]] = Field(default_factory=list)


class FinalAnswerPayload(BaseModel):
    user_visible_answer: str = ""
    answer_format: Literal["markdown", "plain_text", "json", "code", "mixed"] = "markdown"
    direct_answer: str = ""
    key_decisions: list[dict[str, Any]] = Field(default_factory=list)
    caveats: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_questions: list[Any] = Field(default_factory=list)
    follow_up_recommendations: list[Any] = Field(default_factory=list)


class AuditReportPayload(BaseModel):
    target_final_answer_id: str | None = None
    verdict: Literal["pass", "repair_required", "fail"] = "pass"
    audit_checks: list[dict[str, Any]] = Field(default_factory=list)
    blocking_issues: list[dict[str, Any]] = Field(default_factory=list)
    non_blocking_issues: list[Any] = Field(default_factory=list)
    repair_request: dict[str, Any] = Field(default_factory=dict)
    final_delivery_allowed: bool = True


class RepairRequestPayload(BaseModel):
    target_artifact_id: str | None = None
    target_role: str = "synthesizer"
    repair_kind: str = "minor_revision"
    priority: Literal["low", "medium", "high", "critical"] = "medium"
    instructions: list[str] = Field(default_factory=list)
    must_preserve: list[str] = Field(default_factory=list)
    must_remove: list[str] = Field(default_factory=list)
    success_criteria: list[str] = Field(default_factory=list)
    max_attempts: int = 1


class RunSummaryPayload(BaseModel):
    run_id: str = ""
    mode: Literal["balanced", "expert", "expert_council"] = "balanced"
    final_status: Literal["completed", "partial", "failed", "cancelled"] = "completed"
    stages_completed: list[str] = Field(default_factory=list)
    model_calls_used: int = 0
    rounds_used: int = 1
    winning_candidate_id: str | None = None
    major_decisions: list[Any] = Field(default_factory=list)
    major_risks: list[Any] = Field(default_factory=list)
    repairs_performed: list[Any] = Field(default_factory=list)
    degradation_applied: bool = False
    degradation_reason: str | None = None
    latency_ms: int = 0
    token_usage: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Registry: artifact_type -> payload model
# --------------------------------------------------------------------------- #

PAYLOAD_MODELS: dict[str, type[BaseModel]] = {
    BlueprintArtifactType.router_decision.value: RouterDecisionPayload,
    BlueprintArtifactType.plan_dag.value: PlanDagPayload,
    BlueprintArtifactType.expert_candidate.value: ExpertCandidatePayload,
    BlueprintArtifactType.code_design.value: CodeDesignPayload,
    BlueprintArtifactType.code_patch.value: CodePatchPayload,
    BlueprintArtifactType.critic_report.value: CriticReportPayload,
    BlueprintArtifactType.verification_report.value: VerificationReportPayload,
    BlueprintArtifactType.judge_report.value: JudgeReportPayload,
    BlueprintArtifactType.synthesis_plan.value: SynthesisPlanPayload,
    BlueprintArtifactType.final_answer.value: FinalAnswerPayload,
    BlueprintArtifactType.audit_report.value: AuditReportPayload,
    BlueprintArtifactType.repair_request.value: RepairRequestPayload,
    BlueprintArtifactType.run_summary.value: RunSummaryPayload,
}


def payload_model_for(artifact_type: str) -> type[BaseModel] | None:
    """Return the payload model for an artifact_type, or None if unknown."""
    return PAYLOAD_MODELS.get(artifact_type)


def validate_payload(artifact_type: str, payload: dict[str, Any]) -> BaseModel:
    """Validate a raw payload dict against its typed model.

    Raises pydantic.ValidationError on mismatch. Callers that must never raise
    should use app.prompts.artifact_parser instead.
    """
    model = payload_model_for(artifact_type)
    if model is None:
        raise ValueError(f"unknown artifact_type: {artifact_type!r}")
    return model.model_validate(payload or {})
