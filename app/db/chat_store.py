"""Data-access helpers for conversations, runs, and the SSE event log.

Design notes (Local Edition, single process):
- Every SSE event is persisted to the `events` table BEFORE it is delivered.
  The autoincrement `seq` column is the monotonic SSE id used for
  Last-Event-ID resumption, so a browser refresh can replay the full stream.
- Functions take an explicit sqlite3.Connection so they are unit-testable with
  an in-memory database.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

# Run statuses that mean "no more events will be produced".
TERMINAL_STATUSES: frozenset[str] = frozenset(
    {"completed", "partial", "failed", "cancelled"}
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------

def create_conversation(
    conn: sqlite3.Connection, *, conversation_id: str, title: str = ""
) -> None:
    now = _now_iso()
    conn.execute(
        "INSERT INTO conversations (id, title, created_at, updated_at) "
        "VALUES (?, ?, ?, ?)",
        (conversation_id, title, now, now),
    )
    conn.commit()


def get_conversation(
    conn: sqlite3.Connection, conversation_id: str
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT id, title, created_at, updated_at FROM conversations WHERE id = ?",
        (conversation_id,),
    ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "title": row["title"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def touch_conversation(conn: sqlite3.Connection, conversation_id: str) -> None:
    """Bump updated_at so the sidebar can sort by most-recently-active."""
    conn.execute(
        "UPDATE conversations SET updated_at = ? WHERE id = ?",
        (_now_iso(), conversation_id),
    )
    conn.commit()


def rename_conversation(
    conn: sqlite3.Connection, conversation_id: str, title: str
) -> bool:
    cur = conn.execute(
        "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
        (title, _now_iso(), conversation_id),
    )
    conn.commit()
    return cur.rowcount > 0


def delete_conversation(conn: sqlite3.Connection, conversation_id: str) -> bool:
    """Delete a conversation and everything under it.

    runs / events / task_nodes / artifacts all declare
    ON DELETE CASCADE against their parent, and get_connection() enables
    PRAGMA foreign_keys, so a single delete removes the whole thread.
    """
    cur = conn.execute(
        "DELETE FROM conversations WHERE id = ?", (conversation_id,)
    )
    conn.commit()
    return cur.rowcount > 0


def list_conversations(
    conn: sqlite3.Connection, *, limit: int = 200
) -> list[dict[str, Any]]:
    """Sidebar feed: every conversation with a compact summary of its latest
    run (status/mode/preview) and how many turns it holds."""
    rows = conn.execute(
        """
        SELECT
            c.id            AS id,
            c.title         AS title,
            c.created_at    AS created_at,
            c.updated_at    AS updated_at,
            (SELECT COUNT(*) FROM runs r WHERE r.conversation_id = c.id)
                            AS run_count,
            lr.id           AS last_run_id,
            lr.status       AS last_status,
            lr.mode         AS last_mode,
            lr.user_query   AS last_query,
            lr.final_answer AS last_answer
        FROM conversations c
        LEFT JOIN runs lr ON lr.id = (
            SELECT r2.id FROM runs r2
            WHERE r2.conversation_id = c.id
            ORDER BY r2.created_at DESC, r2.rowid DESC
            LIMIT 1
        )
        ORDER BY c.updated_at DESC, c.rowid DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        answer = r["last_answer"] or ""
        out.append(
            {
                "id": r["id"],
                "title": r["title"] or (r["last_query"] or "新对话"),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
                "run_count": int(r["run_count"] or 0),
                "last_run_id": r["last_run_id"],
                "last_status": r["last_status"],
                "last_mode": r["last_mode"],
                "preview": answer[:160],
            }
        )
    return out


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

def create_run(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    conversation_id: str,
    mode: str,
    status: str,
    user_query: str,
    request_limit: int,
    deadline_at: str,
    selected_agents: Sequence[str],
    created_at: str | None = None,
    commit: bool = True,
) -> None:
    now = _now_iso()
    created = created_at or now
    conn.execute(
        "INSERT INTO runs (id, conversation_id, mode, status, user_query, "
        "request_limit, deadline_at, selected_agents, final_answer, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_id,
            conversation_id,
            mode,
            status,
            user_query,
            request_limit,
            deadline_at,
            json.dumps(list(selected_agents), ensure_ascii=False),
            None,
            created,
            now,
        ),
    )
    if commit:
        conn.commit()


def delete_run(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    conversation_id: str | None = None,
    commit: bool = True,
) -> bool:
    """Delete one run and its child records.

    Supplying ``conversation_id`` prevents a replacement request from deleting
    a run that belongs to another conversation.  Child events, task nodes, and
    artifacts are removed by the schema's foreign-key cascades.
    """
    if conversation_id is None:
        cur = conn.execute("DELETE FROM runs WHERE id = ?", (run_id,))
    else:
        cur = conn.execute(
            "DELETE FROM runs WHERE id = ? AND conversation_id = ?",
            (run_id, conversation_id),
        )
    if commit:
        conn.commit()
    return cur.rowcount > 0


def update_run(
    conn: sqlite3.Connection,
    run_id: str,
    *,
    status: str | None = None,
    final_answer: str | None = None,
) -> None:
    sets: list[str] = ["updated_at = ?"]
    params: list[Any] = [_now_iso()]
    if status is not None:
        sets.append("status = ?")
        params.append(status)
    if final_answer is not None:
        sets.append("final_answer = ?")
        params.append(final_answer)
    params.append(run_id)
    conn.execute(f"UPDATE runs SET {', '.join(sets)} WHERE id = ?", params)
    conn.commit()


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "conversation_id": row["conversation_id"],
        "mode": row["mode"],
        "status": row["status"],
        "user_query": row["user_query"],
        "request_limit": row["request_limit"],
        "deadline_at": row["deadline_at"],
        "selected_agents": json.loads(row["selected_agents"] or "[]"),
        "final_answer": row["final_answer"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def get_run(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
    return _row_to_run(row) if row else None


def get_latest_run(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
    ).fetchone()
    return _row_to_run(row) if row else None


def list_runs_for_conversation(
    conn: sqlite3.Connection, conversation_id: str
) -> list[dict[str, Any]]:
    """All runs (turns) of a conversation, oldest first. Used to rebuild a
    thread when reopened from the sidebar and to thread prior turns as context
    into a follow-up question."""
    rows = conn.execute(
        "SELECT * FROM runs WHERE conversation_id = ? "
        "ORDER BY created_at ASC, rowid ASC",
        (conversation_id,),
    ).fetchall()
    return [_row_to_run(r) for r in rows]


def abandon_stale_runs(conn: sqlite3.Connection) -> int:
    """Mark non-terminal runs as failed (process died mid-run). Idempotent.

    Called on startup: in-memory run tasks do not survive a restart, so any run
    still in a non-terminal state is orphaned and must not appear "live".
    """
    placeholders = ",".join("?" for _ in TERMINAL_STATUSES)
    cur = conn.execute(
        f"UPDATE runs SET status = 'failed', updated_at = ? "
        f"WHERE status NOT IN ({placeholders})",
        [_now_iso(), *sorted(TERMINAL_STATUSES)],
    )
    conn.commit()
    return cur.rowcount


# ---------------------------------------------------------------------------
# Events (SSE log)
# ---------------------------------------------------------------------------

def append_event(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    event_type: str,
    data: dict[str, Any] | None = None,
) -> int:
    """Persist an event and return its monotonic seq (used as the SSE id)."""
    cur = conn.execute(
        "INSERT INTO events (id, run_id, type, ts, data) VALUES (?, ?, ?, ?, ?)",
        (
            str(uuid.uuid4()),
            run_id,
            event_type,
            _now_iso(),
            json.dumps(data or {}, ensure_ascii=False),
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def list_events_after(
    conn: sqlite3.Connection, run_id: str, after_seq: int
) -> list[tuple[int, dict[str, Any]]]:
    """Return (seq, wire_event) tuples with seq > after_seq, oldest first."""
    rows = conn.execute(
        "SELECT seq, id, run_id, type, ts, data FROM events "
        "WHERE run_id = ? AND seq > ? ORDER BY seq ASC",
        (run_id, after_seq),
    ).fetchall()
    out: list[tuple[int, dict[str, Any]]] = []
    for r in rows:
        out.append(
            (
                int(r["seq"]),
                {
                    "id": str(r["seq"]),
                    "type": r["type"],
                    "run_id": r["run_id"],
                    "ts": r["ts"],
                    "data": json.loads(r["data"] or "{}"),
                },
            )
        )
    return out
