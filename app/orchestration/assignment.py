"""Pure candidate selection + model assignment (no network/config imports).

Split out of the orchestrator so it stays in the unit-testable kernel: it
depends only on the router decision, the role registry, and ModelProfile data.
The orchestrator layers the network execution on top of these decisions.

Model choice is tier-aware: the router grades a task's difficulty into a
``tier`` index into each role's model ladder (0 = preferred model, higher =
cheaper candidate). ``assign_candidate_models`` honours that tier while still
keeping candidates on distinct models and >= 2 provider families.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.models.selection import select_model_for_role
from app.orchestration.roles import get_role
from app.orchestration.router import RoutingDecision
from app.schemas import ModelProfile

# Candidate role preference orders (mirror app/orchestration/planner.py). All
# ids exist in ROLES / metadata preferred_roles.
_GENERAL_CANDIDATES: tuple[str, ...] = (
    "chief_reasoner", "expert_a", "expert_b", "expert_c",
    "first_principles", "longform_zh",
)
_CODING_CANDIDATES: tuple[str, ...] = (
    "lead_coder", "module_coder", "chief_reasoner", "expert_a",
    "first_principles",
)


@dataclass(frozen=True)
class CandidateAssignment:
    task_id: str
    role: str
    name: str
    model: str
    family: str


def pick_candidate_roles(decision: RoutingDecision) -> list[str]:
    pool = _CODING_CANDIDATES if decision.is_coding else _GENERAL_CANDIDATES
    n = max(1, min(decision.candidate_count, len(pool)))
    return list(pool[:n])


def assign_candidate_models(
    roles: Sequence[str], profiles: list[ModelProfile], *, tier: int = 0
) -> list[CandidateAssignment]:
    """Assign each role a usable model at the given difficulty tier.

    Each role is resolved through its ladder via ``select_model_for_role`` at
    ``tier`` (0 = preferred model). We avoid reusing a model across roles where
    possible so candidates are genuinely independent, and enforce >= 2 provider
    families when the pool allows it.
    """
    usable = [p for p in profiles if p.enabled and p.available]
    if not usable:
        return []

    by_id = {p.api_model: p for p in usable}
    assignments: list[CandidateAssignment] = []
    used_models: set[str] = set()
    used_families: set[str] = set()

    for i, role in enumerate(roles, start=1):
        model = select_model_for_role(role, tier, profiles, exclude=used_models)
        prof = by_id.get(model or "")
        if prof is None:
            # Defensive: ladder/generic selection returned nothing usable; take
            # any not-yet-used model, else reuse the strongest usable one.
            prof = next(
                (p for p in usable if p.api_model not in used_models), usable[0]
            )
            model = prof.api_model
        assignments.append(
            CandidateAssignment(
                task_id=f"cand-{i}",
                role=role,
                name=get_role(role).name_zh,
                model=model,
                family=prof.provider_family,
            )
        )
        used_models.add(model)
        used_families.add(prof.provider_family)

    # Enforce >= 2 provider families when the pool allows it: swap the last
    # assignment for a model from a different family.
    if len(used_families) < 2 and len(assignments) > 1:
        current = next(iter(used_families))
        alt = next(
            (p for p in usable if p.provider_family != current
             and p.api_model not in used_models),
            None,
        ) or next((p for p in usable if p.provider_family != current), None)
        if alt is not None:
            last = assignments[-1]
            assignments[-1] = CandidateAssignment(
                task_id=last.task_id,
                role=last.role,
                name=last.name,
                model=alt.api_model,
                family=alt.provider_family,
            )
    return assignments
