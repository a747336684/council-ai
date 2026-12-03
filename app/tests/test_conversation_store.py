"""Tests for sidebar conversation history: list/get/rename/delete + the
follow-up history preamble used to give a reopened conversation memory."""

import sqlite3
from pathlib import Path

from app.db import chat_store as store
from app.services.history import build_history_preamble as _build_history_preamble

_SCHEMA = Path("app/db/schema.sql").read_text(encoding="utf-8")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.executescript(_SCHEMA)
    return conn


def _seed_run(conn, *, conv, run, query, answer, status="completed"):
    store.create_run(
        conn, run_id=run, conversation_id=conv, mode="balanced",
        status=status, user_query=query, request_limit=1,
        deadline_at="2026-01-01T00:00:00+00:00", selected_agents=["m"],
    )
    if answer is not None:
        store.update_run(conn, run, status=status, final_answer=answer)


def test_list_conversations_orders_by_recent_and_summarizes():
    conn = _conn()
    store.create_conversation(conn, conversation_id="c1", title="first")
    _seed_run(conn, conv="c1", run="r1", query="Q1", answer="A1")
    store.create_conversation(conn, conversation_id="c2", title="second")
    _seed_run(conn, conv="c2", run="r2", query="Q2", answer="A2 body")
    store.touch_conversation(conn, "c2")

    convs = store.list_conversations(conn)
    assert [c["id"] for c in convs] == ["c2", "c1"]  # most recent first
    c2 = convs[0]
    assert c2["run_count"] == 1
    assert c2["last_run_id"] == "r2"
    assert c2["last_status"] == "completed"
    assert c2["preview"] == "A2 body"


def test_empty_conversation_falls_back_to_title():
    conn = _conn()
    store.create_conversation(conn, conversation_id="c1", title="solo title")
    convs = store.list_conversations(conn)
    assert convs[0]["title"] == "solo title"
    assert convs[0]["run_count"] == 0
    assert convs[0]["last_run_id"] is None


def test_get_rename_and_delete_conversation_cascades():
    conn = _conn()
    store.create_conversation(conn, conversation_id="c1", title="t")
    _seed_run(conn, conv="c1", run="r1", query="Q", answer="A")
    store.append_event(conn, run_id="r1", event_type="run.completed", data={})

    assert store.get_conversation(conn, "c1")["title"] == "t"
    assert store.rename_conversation(conn, "c1", "renamed") is True
    assert store.get_conversation(conn, "c1")["title"] == "renamed"

    assert store.delete_conversation(conn, "c1") is True
    assert store.get_conversation(conn, "c1") is None
    # cascade removed the run and its events
    assert store.get_run(conn, "r1") is None
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_delete_missing_conversation_returns_false():
    conn = _conn()
    assert store.delete_conversation(conn, "nope") is False
    assert store.rename_conversation(conn, "nope", "x") is False


def test_delete_run_is_scoped_and_cascades_children():
    conn = _conn()
    store.create_conversation(conn, conversation_id="c1", title="one")
    store.create_conversation(conn, conversation_id="c2", title="two")
    _seed_run(conn, conv="c1", run="r1", query="old", answer="answer")
    _seed_run(conn, conv="c2", run="r2", query="keep", answer="answer")
    store.append_event(conn, run_id="r1", event_type="run.completed", data={})

    assert store.delete_run(conn, "r1", conversation_id="c2") is False
    assert store.get_run(conn, "r1") is not None
    assert store.delete_run(conn, "r1", conversation_id="c1") is True
    assert store.get_run(conn, "r1") is None
    assert store.get_run(conn, "r2") is not None
    assert conn.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0


def test_list_runs_for_conversation_oldest_first():
    conn = _conn()
    store.create_conversation(conn, conversation_id="c1")
    _seed_run(conn, conv="c1", run="r1", query="Q1", answer="A1")
    _seed_run(conn, conv="c1", run="r2", query="Q2", answer="A2")
    runs = store.list_runs_for_conversation(conn, "c1")
    assert [r["id"] for r in runs] == ["r1", "r2"]


def test_history_preamble_includes_prior_completed_turns():
    runs = [
        {"user_query": "Q1", "final_answer": "A1"},
        {"user_query": "Q2", "final_answer": ""},  # skipped: no answer
        {"user_query": "Q3", "final_answer": "A3"},
    ]
    text = _build_history_preamble(runs)
    assert "[对话历史]" in text
    assert "用户：Q1" in text and "助手：A1" in text
    assert "用户：Q3" in text and "助手：A3" in text
    assert "Q2" not in text  # incomplete turn excluded
    assert text.endswith("\n")


def test_history_preamble_empty_when_no_completed_turns():
    assert _build_history_preamble([]) == ""
    assert _build_history_preamble([{"user_query": "Q", "final_answer": ""}]) == ""


def test_history_preamble_keeps_all_completed_turns_in_full():
    runs = [
        {"user_query": f"Q{i}", "final_answer": "x" * 5000 if i == 0 else f"A{i}"}
        for i in range(10)
    ]
    text = _build_history_preamble(runs)
    assert "Q0" in text and "Q9" in text
    assert "x" * 5000 in text
    assert "…（节选）" not in text
