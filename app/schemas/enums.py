"""Enumerations shared across the core contracts."""

from __future__ import annotations

from enum import Enum


class RunMode(str, Enum):
    balanced = "balanced"
    expert = "expert"
    expert_council = "expert_council"


class RunStatus(str, Enum):
    created = "created"
    routing = "routing"
    planning = "planning"
    solving = "solving"
    critiquing = "critiquing"
    verifying = "verifying"
    judging = "judging"
    synthesizing = "synthesizing"
    auditing = "auditing"
    repairing = "repairing"
    completed = "completed"
    partial = "partial"
    failed = "failed"
    cancelled = "cancelled"


class TaskStatus(str, Enum):
    pending = "pending"
    ready = "ready"
    running = "running"
    done = "done"
    failed = "failed"
    skipped = "skipped"


class ArtifactType(str, Enum):
    plan = "plan"
    candidate = "candidate"
    critique = "critique"
    verification = "verification"
    judgement = "judgement"
    synthesis = "synthesis"
    audit = "audit"
    tool_observation = "tool_observation"


class ModelGroup(str, Enum):
    fast = "fast"
    intelligent = "intelligent"
    unknown = "unknown"


class SSEEventType(str, Enum):
    run_created = "run.created"
    run_stage_changed = "run.stage_changed"
    agent_started = "agent.started"
    agent_delta = "agent.delta"
    agent_completed = "agent.completed"
    agent_failed = "agent.failed"
    artifact_created = "artifact.created"
    tool_started = "tool.started"
    tool_completed = "tool.completed"
    judge_completed = "judge.completed"
    run_completed = "run.completed"
    run_failed = "run.failed"
    run_cancelled = "run.cancelled"
