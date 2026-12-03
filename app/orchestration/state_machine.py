"""Run state machine: valid RunStatus transitions + per-mode stage sequences.

The pipeline is largely linear (routing -> planning -> ... -> auditing) with two
escape hatches: any working stage may abort to failed/cancelled/partial or
complete, and post-solve stages may loop back through `repairing` for another
solving round. Guarding transitions here keeps the orchestrator from writing
nonsensical status jumps to the run record.
"""

from __future__ import annotations

from app.schemas.enums import RunMode, RunStatus

TERMINAL_STATUSES: frozenset[RunStatus] = frozenset(
    {
        RunStatus.completed,
        RunStatus.partial,
        RunStatus.failed,
        RunStatus.cancelled,
    }
)

# Ordered working stages of the linear pipeline.
_PIPELINE: tuple[RunStatus, ...] = (
    RunStatus.created,
    RunStatus.routing,
    RunStatus.planning,
    RunStatus.solving,
    RunStatus.critiquing,
    RunStatus.verifying,
    RunStatus.judging,
    RunStatus.synthesizing,
    RunStatus.auditing,
)
_ORDER: dict[RunStatus, int] = {s: i for i, s in enumerate(_PIPELINE)}
_SOLVING_IDX = _ORDER[RunStatus.solving]


def is_terminal(status: RunStatus) -> bool:
    return status in TERMINAL_STATUSES


def can_transition(src: RunStatus, dst: RunStatus) -> bool:
    """Return True if a run may move from `src` to `dst`."""
    if src in TERMINAL_STATUSES:
        return False
    if src == dst:
        return False
    # Abort / early-terminate is allowed from any non-terminal state.
    if dst in (RunStatus.failed, RunStatus.cancelled, RunStatus.partial):
        return True
    # Completion only once real work has started (>= solving) or after repair.
    if dst == RunStatus.completed:
        return src == RunStatus.repairing or (
            src in _ORDER and _ORDER[src] >= _SOLVING_IDX
        )
    # Loop back for another round via repairing (only post-solve stages).
    if dst == RunStatus.repairing:
        return src in _ORDER and _ORDER[src] >= _SOLVING_IDX
    if src == RunStatus.repairing:
        return dst in _ORDER and _ORDER[dst] >= _SOLVING_IDX
    # Otherwise: only forward moves along the linear pipeline.
    if src in _ORDER and dst in _ORDER:
        return _ORDER[dst] > _ORDER[src]
    return False


def assert_transition(src: RunStatus, dst: RunStatus) -> None:
    if not can_transition(src, dst):
        raise ValueError(f"invalid run transition: {src.value} -> {dst.value}")


# Which working stages each mode actually visits. Balanced skips the explicit
# verifying stage (no code execution) to stay near the ~7-call budget; expert
# and council add verification.
_MODE_STAGES: dict[RunMode, tuple[RunStatus, ...]] = {
    RunMode.balanced: (
        RunStatus.routing,
        RunStatus.planning,
        RunStatus.solving,
        RunStatus.critiquing,
        RunStatus.judging,
        RunStatus.synthesizing,
        RunStatus.auditing,
    ),
    RunMode.expert: (
        RunStatus.routing,
        RunStatus.planning,
        RunStatus.solving,
        RunStatus.critiquing,
        RunStatus.verifying,
        RunStatus.judging,
        RunStatus.synthesizing,
        RunStatus.auditing,
    ),
    RunMode.expert_council: (
        RunStatus.routing,
        RunStatus.planning,
        RunStatus.solving,
        RunStatus.critiquing,
        RunStatus.verifying,
        RunStatus.judging,
        RunStatus.synthesizing,
        RunStatus.auditing,
    ),
}


def stage_sequence(mode: RunMode) -> list[RunStatus]:
    """The ordered working stages a mode passes through (excludes terminals)."""
    return list(_MODE_STAGES[mode])
