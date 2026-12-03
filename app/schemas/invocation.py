"""AgentInvocation envelope (Part 2 of the blueprint).

This is what the orchestrator injects at runtime as the machine-readable task
context for a single DAG node. It is serialized to JSON and appended after the
GLOBAL_PROTOCOL_v1 and the role prompt (see app/prompts/protocol_v1.compose).

Strictly typed at the top level, tolerant inside the free-form task/inputs
sections so the orchestrator can attach whatever upstream artifacts a node
needs without schema churn.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"


class RunContext(BaseModel):
    run_id: str
    conversation_id: str | None = None
    mode: str = "balanced"
    stage: str = "solving"
    round: int = 1
    # Align with MAX_COUNCIL_ROUNDS (expert council user max = 4). Doc Part 2
    # example used 3; runtime council supports up to 4 parallel rounds.
    max_rounds: int = 4
    user_language: str = "zh-CN"
    created_at: str = ""


class NodeContext(BaseModel):
    node_id: str
    role_id: str
    role_name: str = ""
    artifact_type_required: str
    depends_on: list[str] = Field(default_factory=list)
    hard_constraints: list[str] = Field(default_factory=list)
    soft_preferences: list[str] = Field(default_factory=list)


class TaskContext(BaseModel):
    user_request: str = ""
    normalized_objective: str = ""
    context_summary: str = ""
    acceptance_criteria: list[Any] = Field(default_factory=list)
    known_constraints: list[Any] = Field(default_factory=list)
    unknowns: list[Any] = Field(default_factory=list)


class InputsContext(BaseModel):
    source_context: list[Any] = Field(default_factory=list)
    upstream_artifacts: list[Any] = Field(default_factory=list)
    candidate_artifacts: list[Any] = Field(default_factory=list)
    rubric: dict[str, Any] | None = None


class OutputContract(BaseModel):
    must_return_json: bool = True
    required_artifact_type: str
    schema_version: str = SCHEMA_VERSION


class AgentInvocation(BaseModel):
    schema_version: str = SCHEMA_VERSION
    run: RunContext
    node: NodeContext
    task: TaskContext = Field(default_factory=TaskContext)
    inputs: InputsContext = Field(default_factory=InputsContext)
    output_contract: OutputContract

    def to_prompt_json(self) -> str:
        """Compact but readable JSON block for prompt injection."""
        return self.model_dump_json(indent=2, exclude_none=False)


def build_invocation(
    *,
    run_id: str,
    node_id: str,
    role_id: str,
    role_name: str,
    artifact_type_required: str,
    mode: str,
    stage: str,
    user_request: str,
    round_: int = 1,
    max_rounds: int = 4,
    conversation_id: str | None = None,
    created_at: str = "",
    depends_on: list[str] | None = None,
    hard_constraints: list[str] | None = None,
    task: TaskContext | None = None,
    inputs: InputsContext | None = None,
) -> AgentInvocation:
    """Convenience builder used by the orchestrator when scheduling a node."""
    return AgentInvocation(
        run=RunContext(
            run_id=run_id,
            conversation_id=conversation_id,
            mode=mode,
            stage=stage,
            round=round_,
            max_rounds=max_rounds,
            created_at=created_at,
        ),
        node=NodeContext(
            node_id=node_id,
            role_id=role_id,
            role_name=role_name,
            artifact_type_required=artifact_type_required,
            depends_on=depends_on or [],
            hard_constraints=hard_constraints or [],
        ),
        task=task or TaskContext(user_request=user_request),
        inputs=inputs or InputsContext(),
        output_contract=OutputContract(required_artifact_type=artifact_type_required),
    )
