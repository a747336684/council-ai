"""Planner: turn a RoutingDecision into a concrete task DAG.

Balanced (non-coding) shape, N = candidate_count:

    cand-1 .. cand-N  (parallel, no deps)
            |  \
         critic  (deps: all candidates)
            |
         judge-1  (deps: candidates + critic)
            |
          synth   (deps: judges)
            |
          audit   (deps: synth)

Expert / council add a second judge and a verifier; coding tasks insert a
code-review step and always verify. The default balanced/moderate plan is
3 candidates + critic + 1 judge + synth + audit = 7 model calls, matching the
spec's ~7-call Balanced budget.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.orchestration.dag import TaskSpec
from app.orchestration.roles import ROLES
from app.orchestration.router import RoutingDecision
from app.schemas.enums import RunMode

# Candidate role preference orders (all ids exist in ROLES / metadata).
_GENERAL_CANDIDATES: tuple[str, ...] = (
    "chief_reasoner", "expert_a", "expert_b", "expert_c",
    "first_principles", "longform_zh",
)
_CODING_CANDIDATES: tuple[str, ...] = (
    "lead_coder", "module_coder", "chief_reasoner", "expert_a",
    "first_principles",
)


@dataclass(frozen=True)
class PlannedTask:
    id: str
    role: str
    objective: str
    dependencies: tuple[str, ...]


def _pick_candidates(decision: RoutingDecision) -> list[str]:
    pool = _CODING_CANDIDATES if decision.is_coding else _GENERAL_CANDIDATES
    n = max(1, min(decision.candidate_count, len(pool)))
    return list(pool[:n])


def plan(query: str, decision: RoutingDecision) -> list[PlannedTask]:
    q = (query or "").strip()
    snippet = q[:120]
    tasks: list[PlannedTask] = []

    candidates = _pick_candidates(decision)
    cand_ids: list[str] = []
    for i, role in enumerate(candidates, start=1):
        tid = f"cand-{i}-{role}"
        cand_ids.append(tid)
        tasks.append(
            PlannedTask(tid, role, f"独立产出候选答案：{snippet}", ())
        )

    cand_tuple = tuple(cand_ids)

    # Coding: review candidate code before critique.
    review_ids: tuple[str, ...] = ()
    if decision.is_coding:
        tasks.append(
            PlannedTask("review", "code_reviewer", "审查候选代码并指出缺陷。", cand_tuple)
        )
        review_ids = ("review",)

    tasks.append(
        PlannedTask("critic", "critic", "批判候选答案，找出漏洞与风险。", cand_tuple)
    )

    judge_deps = cand_tuple + ("critic",) + review_ids
    judge_n = 2 if decision.mode in (RunMode.expert, RunMode.expert_council) else 1
    judge_ids: list[str] = []
    for j in range(1, judge_n + 1):
        jid = f"judge-{j}"
        judge_ids.append(jid)
        tasks.append(
            PlannedTask(jid, "judge", "盲评候选答案并给出评分与理由。", judge_deps)
        )

    tasks.append(
        PlannedTask(
            "synth", "synthesizer",
            "融合优胜候选与批判意见，产出终稿。", tuple(judge_ids),
        )
    )
    tasks.append(
        PlannedTask("audit", "auditor", "终审事实一致性与验收标准。", ("synth",))
    )

    if decision.is_coding or decision.mode in (RunMode.expert, RunMode.expert_council):
        tasks.append(
            PlannedTask("verify", "verifier", "跑测试 / 集成，判定是否收敛。", ("audit",))
        )

    # Safety: every planned role must exist in the registry.
    for t in tasks:
        if t.role not in ROLES:
            raise KeyError(f"planner produced unknown role: {t.role!r}")
    return tasks


def to_task_specs(planned: list[PlannedTask]) -> list[TaskSpec]:
    return [
        TaskSpec(
            id=p.id,
            role=p.role,
            objective=p.objective,
            dependencies=p.dependencies,
        )
        for p in planned
    ]
