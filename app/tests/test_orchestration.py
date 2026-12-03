"""Tests for the L3 orchestration kernel (roles, state machine, DAG, router,
planner). Async tests use asyncio.run so they need no pytest-asyncio plugin.
"""

from __future__ import annotations

import asyncio

from app.orchestration.dag import (
    DagError,
    TaskSpec,
    run_dag,
    topological_layers,
    validate_dag,
)
from app.orchestration.planner import plan, to_task_specs
from app.orchestration.roles import ROLES, candidate_role_ids, get_role
from app.orchestration.router import route
from app.orchestration.state_machine import (
    TERMINAL_STATUSES,
    can_transition,
    is_terminal,
    stage_sequence,
)
from app.schemas.enums import RunMode, RunStatus


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

def test_registry_has_16_roles() -> None:
    assert len(ROLES) == 16


def test_role_ids_match_keys_and_stage_is_runstatus() -> None:
    for rid, spec in ROLES.items():
        assert spec.id == rid
        assert isinstance(spec.stage, RunStatus)
        assert spec.selection_role  # non-empty


def test_judge_panel_has_two_instances() -> None:
    assert ROLES["judge"].default_instances == 2


def test_candidate_roles_are_solving_stage() -> None:
    cands = candidate_role_ids()
    assert len(cands) >= 3
    for rid in cands:
        assert ROLES[rid].stage == RunStatus.solving


def test_get_role_unknown_raises() -> None:
    try:
        get_role("does-not-exist")
    except KeyError:
        pass
    else:
        raise AssertionError("expected KeyError")


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------

def test_forward_transitions_allowed() -> None:
    assert can_transition(RunStatus.created, RunStatus.routing)
    assert can_transition(RunStatus.routing, RunStatus.planning)
    assert can_transition(RunStatus.solving, RunStatus.judging)  # skip forward ok


def test_backward_and_self_transitions_blocked() -> None:
    assert not can_transition(RunStatus.planning, RunStatus.routing)
    assert not can_transition(RunStatus.solving, RunStatus.solving)


def test_terminal_states_have_no_exits() -> None:
    for term in TERMINAL_STATUSES:
        assert is_terminal(term)
        assert not can_transition(term, RunStatus.solving)
        assert not can_transition(term, RunStatus.completed)


def test_abort_allowed_from_any_working_stage() -> None:
    for s in (RunStatus.routing, RunStatus.solving, RunStatus.judging):
        assert can_transition(s, RunStatus.failed)
        assert can_transition(s, RunStatus.cancelled)


def test_completion_requires_solving_started() -> None:
    assert not can_transition(RunStatus.routing, RunStatus.completed)
    assert can_transition(RunStatus.auditing, RunStatus.completed)
    assert can_transition(RunStatus.repairing, RunStatus.completed)


def test_repair_loop() -> None:
    assert can_transition(RunStatus.auditing, RunStatus.repairing)
    assert can_transition(RunStatus.repairing, RunStatus.solving)
    assert not can_transition(RunStatus.routing, RunStatus.repairing)


def test_stage_sequences_are_internally_valid() -> None:
    for mode in (RunMode.balanced, RunMode.expert, RunMode.expert_council):
        seq = stage_sequence(mode)
        assert seq[0] == RunStatus.routing
        for a, b in zip(seq, seq[1:]):
            assert can_transition(a, b), f"{mode}: {a} -> {b} invalid"
        assert can_transition(seq[-1], RunStatus.completed)
    # Balanced skips explicit verifying; expert includes it.
    assert RunStatus.verifying not in stage_sequence(RunMode.balanced)
    assert RunStatus.verifying in stage_sequence(RunMode.expert)


# ---------------------------------------------------------------------------
# DAG structure
# ---------------------------------------------------------------------------

def _diamond() -> list[TaskSpec]:
    return [
        TaskSpec("a", "router"),
        TaskSpec("b", "expert_a", dependencies=("a",)),
        TaskSpec("c", "expert_b", dependencies=("a",)),
        TaskSpec("d", "synthesizer", dependencies=("b", "c")),
    ]


def test_topological_layers() -> None:
    layers = topological_layers(_diamond())
    assert layers == [["a"], ["b", "c"], ["d"]]


def test_cycle_detected() -> None:
    tasks = [
        TaskSpec("x", "r", dependencies=("y",)),
        TaskSpec("y", "r", dependencies=("x",)),
    ]
    try:
        topological_layers(tasks)
    except DagError:
        pass
    else:
        raise AssertionError("expected DagError for cycle")


def test_unknown_dependency_and_dupes() -> None:
    for bad in (
        [TaskSpec("a", "r", dependencies=("ghost",))],
        [TaskSpec("a", "r"), TaskSpec("a", "r")],
    ):
        try:
            validate_dag(bad)
        except DagError:
            continue
        raise AssertionError("expected DagError")


# ---------------------------------------------------------------------------
# DAG async scheduler
# ---------------------------------------------------------------------------

def test_run_dag_success_respects_dependencies() -> None:
    order: list[str] = []

    async def ex(t: TaskSpec):
        order.append(t.id)
        await asyncio.sleep(0)
        return f"ok:{t.id}"

    res = asyncio.run(run_dag(_diamond(), ex, concurrency=4))
    assert all(r.status == "done" for r in res.values())
    assert res["d"].result == "ok:d"
    # a before b and c; b and c before d
    assert order.index("a") < order.index("b")
    assert order.index("a") < order.index("c")
    assert order.index("b") < order.index("d")
    assert order.index("c") < order.index("d")


def test_run_dag_failure_skips_dependents() -> None:
    async def ex(t: TaskSpec):
        if t.id == "b":
            raise RuntimeError("boom")
        return "ok"

    res = asyncio.run(run_dag(_diamond(), ex, concurrency=4))
    assert res["a"].status == "done"
    assert res["b"].status == "failed"
    assert res["b"].error == "boom"
    assert res["c"].status == "done"
    # d depends on b (failed) -> skipped
    assert res["d"].status == "skipped"


def test_run_dag_concurrency_cap_is_respected() -> None:
    peak = 0
    active = 0

    async def ex(t: TaskSpec):
        nonlocal peak, active
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return "ok"

    # 5 independent tasks, concurrency 2 -> peak must never exceed 2.
    tasks = [TaskSpec(f"t{i}", "expert_a") for i in range(5)]
    asyncio.run(run_dag(tasks, ex, concurrency=2))
    assert peak <= 2, f"peak concurrency {peak} exceeded cap"


def test_run_dag_cancel_marks_pending_cancelled() -> None:
    cancel = asyncio.Event()

    async def ex(t: TaskSpec):
        if t.id == "a":
            cancel.set()  # cancel after first task starts
        return "ok"

    res = asyncio.run(run_dag(_diamond(), ex, concurrency=1, cancel=cancel))
    # a completes; downstream tasks should be cancelled (not run).
    assert res["a"].status in ("done", "cancelled")
    assert res["d"].status in ("cancelled", "skipped")


# ---------------------------------------------------------------------------
# Router
# ---------------------------------------------------------------------------

def test_router_simple_query() -> None:
    d = route("你好")
    assert d.complexity == "simple"
    assert d.candidate_count == 2
    assert d.mode == RunMode.balanced


def test_router_detects_coding() -> None:
    d = route("帮我写一个快排函数，并修复这个报错")
    assert d.is_coding is True


def test_router_complex_query() -> None:
    q = "请对比微服务与单体架构的利弊，并分析在高并发场景下的权衡与设计策略"
    d = route(q)
    assert d.complexity == "complex"
    assert d.candidate_count >= 4


def test_router_respects_requested_mode() -> None:
    d = route("你好", requested_mode=RunMode.expert_council)
    assert d.mode == RunMode.expert_council
    assert d.candidate_count >= 6
    d2 = route("你好", requested_mode="expert")
    assert d2.mode == RunMode.expert


# ---------------------------------------------------------------------------
# Planner
# ---------------------------------------------------------------------------

def test_balanced_moderate_plan_is_7_calls() -> None:
    # >40 chars, no complex-signal keywords, non-coding => moderate.
    q = "请帮我把下面这段杂乱的会议记录整理成一份条理清晰的纪要，并总结出主要结论和后续待办事项"
    d = route(q)
    assert d.complexity == "moderate", d.rationale
    tasks = plan(q, d)
    roles = [t.role for t in tasks]
    assert len(tasks) == 7, roles
    assert roles.count("critic") == 1
    assert roles.count("judge") == 1
    assert roles.count("synthesizer") == 1
    assert roles.count("auditor") == 1
    assert sum(1 for r in roles if ROLES[r].is_candidate) == 3
    validate_dag(to_task_specs(tasks))


def test_coding_plan_has_review_and_verify() -> None:
    d = route("实现一个 LRU 缓存类，并给出单元测试代码")
    tasks = plan("实现一个 LRU 缓存类，并给出单元测试代码", d)
    roles = {t.role for t in tasks}
    assert "code_reviewer" in roles
    assert "verifier" in roles
    validate_dag(to_task_specs(tasks))


def test_expert_council_uses_two_judges() -> None:
    d = route("设计一套高可用的支付系统架构", requested_mode=RunMode.expert_council)
    tasks = plan("设计一套高可用的支付系统架构", d)
    judges = [t for t in tasks if t.role == "judge"]
    assert len(judges) == 2
    validate_dag(to_task_specs(tasks))


def test_plan_dag_executes_end_to_end() -> None:
    d = route("分析远程办公的利弊并给出建议")
    specs = to_task_specs(plan("分析远程办公的利弊并给出建议", d))

    async def ex(t: TaskSpec):
        return t.role

    res = asyncio.run(run_dag(specs, ex, concurrency=3))
    assert all(r.status == "done" for r in res.values())
    assert len(res) == len(specs)
