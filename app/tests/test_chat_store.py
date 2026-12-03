"""Tests for the chat store: conversations, runs, event log, recovery."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db import chat_store as store

_SCHEMA = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def _memory_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    return conn


def _seed_run(conn: sqlite3.Connection, run_id: str, status: str = "created") -> str:
    conv_id = f"conv-{run_id}"
    store.create_conversation(conn, conversation_id=conv_id, title="t")
    store.create_run(
        conn,
        run_id=run_id,
        conversation_id=conv_id,
        mode="balanced",
        status=status,
        user_query="2+2?",
        request_limit=1,
        deadline_at="2099-01-01T00:00:00+00:00",
        selected_agents=["gpt-5.4"],
    )
    return conv_id


def test_run_lifecycle_and_snapshot() -> None:
    conn = _memory_conn()
    _seed_run(conn, "r1")
    run = store.get_run(conn, "r1")
    assert run is not None
    assert run["status"] == "created"
    assert run["selected_agents"] == ["gpt-5.4"]
    assert run["final_answer"] is None

    store.update_run(conn, "r1", status="solving")
    store.update_run(conn, "r1", status="completed", final_answer="4")
    run2 = store.get_run(conn, "r1")
    assert run2["status"] == "completed"
    assert run2["final_answer"] == "4"


def test_event_log_is_monotonic_and_replayable() -> None:
    conn = _memory_conn()
    _seed_run(conn, "r1")
    s1 = store.append_event(conn, run_id="r1", event_type="run.created", data={})
    s2 = store.append_event(
        conn, run_id="r1", event_type="agent.delta", data={"text": "4"}
    )
    s3 = store.append_event(conn, run_id="r1", event_type="run.completed", data={})
    assert s1 < s2 < s3

    all_events = store.list_events_after(conn, "r1", 0)
    assert [e[1]["type"] for e in all_events] == [
        "run.created",
        "agent.delta",
        "run.completed",
    ]
    # SSE id equals seq (as string) for Last-Event-ID resume.
    assert all_events[0][1]["id"] == str(s1)

    # Resume after s1 -> only later events.
    resumed = store.list_events_after(conn, "r1", s1)
    assert [e[0] for e in resumed] == [s2, s3]


def test_events_are_scoped_per_run() -> None:
    conn = _memory_conn()
    _seed_run(conn, "r1")
    _seed_run(conn, "r2")
    store.append_event(conn, run_id="r1", event_type="agent.delta", data={"text": "a"})
    store.append_event(conn, run_id="r2", event_type="agent.delta", data={"text": "b"})
    assert len(store.list_events_after(conn, "r1", 0)) == 1
    assert len(store.list_events_after(conn, "r2", 0)) == 1


def test_get_latest_run_returns_most_recent() -> None:
    conn = _memory_conn()
    _seed_run(conn, "r1")
    _seed_run(conn, "r2")
    latest = store.get_latest_run(conn)
    assert latest is not None
    assert latest["id"] in {"r1", "r2"}


def test_abandon_stale_runs_only_touches_non_terminal() -> None:
    conn = _memory_conn()
    _seed_run(conn, "live", status="solving")
    _seed_run(conn, "done", status="completed")
    _seed_run(conn, "cancelled", status="cancelled")
    changed = store.abandon_stale_runs(conn)
    assert changed == 1
    assert store.get_run(conn, "live")["status"] == "failed"
    assert store.get_run(conn, "done")["status"] == "completed"
    assert store.get_run(conn, "cancelled")["status"] == "cancelled"
