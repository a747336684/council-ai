"""Orchestration kernel (L3).

Pure-logic building blocks for the multi-agent pipeline:
- roles:         the 16-role registry (maps pipeline roles -> selection roles).
- state_machine: valid RunStatus transitions + per-mode stage sequences.
- dag:           TaskSpec DAG validation, layering, and an async scheduler.
- router:        heuristic classification of a query -> mode/complexity.
- planner:       decompose a query into a concrete task DAG.

Everything here is free of network/config imports so it is unit-testable in
isolation. L4 wires this kernel into live run execution (parallel model calls).
"""

from __future__ import annotations

from app.orchestration.dag import (
    DagError,
    TaskSpec,
    run_dag,
    topological_layers,
    validate_dag,
)
from app.orchestration.planner import PlannedTask, plan, to_task_specs
from app.orchestration.roles import (
    ROLES,
    RoleSpec,
    candidate_role_ids,
    get_role,
)
from app.orchestration.router import RoutingDecision, route
from app.orchestration.state_machine import (
    TERMINAL_STATUSES,
    assert_transition,
    can_transition,
    is_terminal,
    stage_sequence,
)

__all__ = [
    "DagError",
    "TaskSpec",
    "run_dag",
    "topological_layers",
    "validate_dag",
    "PlannedTask",
    "plan",
    "to_task_specs",
    "ROLES",
    "RoleSpec",
    "candidate_role_ids",
    "get_role",
    "RoutingDecision",
    "route",
    "TERMINAL_STATUSES",
    "assert_transition",
    "can_transition",
    "is_terminal",
    "stage_sequence",
]
