"""Tests for the L4 orchestrator wiring: candidate role selection, diversity-
aware model assignment, and the run_store DAO (against in-memory SQLite).

The full network run is validated at runtime; here we cover the deterministic
logic and persistence that we can exercise without httpx / a live upstream.
"""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from app.db import chat_store, run_store
from app.models.metadata import build_profile
from app.orchestration.assignment import (
    assign_candidate_models,
    pick_candidate_roles,
)
from app.orchestration.router import route

_SCHEMA = Path(__file__).resolve().parents[1] / "db" / "schema.sql"


def _mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    return conn


def _seed_run(conn: sqlite3.Connection) -> str:
    conv_id = str(uuid.uuid4())
    run_id = str(uuid.uuid4())
    chat_store.create_conversation(conn, conversation_id=conv_id, title="t")
    chat_store.create_run(
        conn, run_id=run_id, conversation_id=conv_id, mode="balanced",
        status="created", user_query="q", request_limit=4,
        deadline_at="2099-01-01T00:00:00+00:00", selected_agents=["m1"],
    )
    return run_id


# ---------------------------------------------------------------------------
# Candidate role selection
# ---------------------------------------------------------------------------

def test_pick_roles_counts_track_candidate_budget() -> None:
    simple = route("你好")
    assert len(pick_candidate_roles(simple)) == simple.candidate_count == 2
    complex_q = route(
        "请对比微服务与单体架构的利弊，并分析高并发下的权衡与设计策略"
    )
    assert len(pick_candidate_roles(complex_q)) == complex_q.candidate_count


def test_coding_query_uses_coder_roles() -> None:
    d = route("实现一个 LRU 缓存类并给出单元测试")
    roles = pick_candidate_roles(d)
    assert roles[0] == "lead_coder"


# ---------------------------------------------------------------------------
# Model assignment (distinctness + family diversity)
# ---------------------------------------------------------------------------

def test_assignment_prefers_distinct_models_and_two_families() -> None:
    profiles = [
        build_profile(m, available=True)
        for m in ["gpt-5.6-sol", "sonnet-5", "gemini-3.1-pro", "deepseek-v4-pro"]
    ]
    roles = ["chief_reasoner", "expert_a", "expert_b"]
    assigns = assign_candidate_models(roles, profiles)
    assert len(assigns) == 3
    assert len({a.model for a in assigns}) == 3  # all distinct
    assert len({a.family for a in assigns}) >= 2  # >= 2 families
    assert [a.task_id for a in assigns] == ["cand-1", "cand-2", "cand-3"]


def test_assignment_swaps_in_second_family_when_possible() -> None:
    # First two roles would both pick OpenAI; assignment should pull a second
    # family in for diversity.
    profiles = [
        build_profile("gpt-5.6-sol", available=True),
        build_profile("gpt-5.5", available=True),
        build_profile("opus-4.8", available=True),  # Anthropic
    ]
    assigns = assign_candidate_models(["chief_reasoner", "expert_a"], profiles)
    assert len({a.family for a in assigns}) >= 2


def test_assignment_single_family_pool_does_not_crash() -> None:
    profiles = [
        build_profile("gpt-5.6-sol", available=True),
        build_profile("gpt-5.5", available=True),
        build_profile("gpt-5.4", available=True),
    ]
    assigns = assign_candidate_models(["chief_reasoner", "expert_a", "module_coder"], profiles)
    assert len(assigns) == 3
    assert len({a.model for a in assigns}) == 3  # still distinct models


def test_assignment_empty_when_no_usable_models() -> None:
    disabled = build_profile("auto", available=True)  # off-spec => enabled False
    assert disabled.enabled is False
    assert assign_candidate_models(["expert_a"], [disabled]) == []


# ---------------------------------------------------------------------------
# run_store persistence
# ---------------------------------------------------------------------------

def test_task_node_and_artifact_roundtrip() -> None:
    conn = _mem_db()
    run_id = _seed_run(conn)

    run_store.create_task_node(
        conn, node_id="cand-1", run_id=run_id, role="expert_a",
        objective="answer", status="pending", assigned_model="gpt-5.6-sol",
    )
    run_store.update_task_node_status(conn, "cand-1", status="running")
    run_store.update_task_node_status(conn, "cand-1", status="done")

    nodes = run_store.list_task_nodes(conn, run_id)
    assert len(nodes) == 1
    assert nodes[0]["status"] == "done"
    assert nodes[0]["assigned_model"] == "gpt-5.6-sol"
    assert nodes[0]["dependencies"] == []

    run_store.create_artifact(
        conn, artifact_id=str(uuid.uuid4()), run_id=run_id, task_id="cand-1",
        author_role="expert_a", model="gpt-5.6-sol", artifact_type="candidate",
        content="hello world",
    )
    arts = run_store.list_artifacts(conn, run_id)
    assert len(arts) == 1
    assert arts[0]["type"] == "candidate"
    assert arts[0]["content"] == "hello world"
    assert arts[0]["task_id"] == "cand-1"


def test_task_node_dependencies_persist_as_json() -> None:
    conn = _mem_db()
    run_id = _seed_run(conn)
    run_store.create_task_node(
        conn, node_id="synth", run_id=run_id, role="synthesizer",
        objective="merge", status="running",
        dependencies=["cand-1", "cand-2"], assigned_model="opus-4.8",
    )
    nodes = run_store.list_task_nodes(conn, run_id)
    assert nodes[0]["dependencies"] == ["cand-1", "cand-2"]
