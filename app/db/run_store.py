"""Data-access helpers for task_nodes and artifacts (the orchestration graph).

Like chat_store, every function takes an explicit sqlite3.Connection so it can
be unit-tested against an in-memory database with no app config dependency.

JSON-typed columns (dependencies, acceptance_criteria, claims, evidence_ids)
are stored as TEXT-encoded JSON, matching schema.sql.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------------------------------------------------------------------------
# Task nodes
# ---------------------------------------------------------------------------

def create_task_node(
    conn: sqlite3.Connection,
    *,
    node_id: str,
    run_id: str,
    role: str,
    objective: str,
    status: str,
    dependencies: Sequence[str] = (),
    acceptance_criteria: Sequence[str] = (),
    assigned_model: str | None = None,
    prompt_version: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO task_nodes (id, run_id, role, objective, dependencies, "
        "acceptance_criteria, status, assigned_model, prompt_version) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            node_id,
            run_id,
            role,
            objective,
            json.dumps(list(dependencies), ensure_ascii=False),
            json.dumps(list(acceptance_criteria), ensure_ascii=False),
            status,
            assigned_model,
            prompt_version,
        ),
    )
    conn.commit()


def update_task_node_status(
    conn: sqlite3.Connection,
    node_id: str,
    *,
    status: str,
    assigned_model: str | None = None,
) -> None:
    if assigned_model is None:
        conn.execute(
            "UPDATE task_nodes SET status = ? WHERE id = ?", (status, node_id)
        )
    else:
        conn.execute(
            "UPDATE task_nodes SET status = ?, assigned_model = ? WHERE id = ?",
            (status, assigned_model, node_id),
        )
    conn.commit()


def _row_to_node(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "role": row["role"],
        "objective": row["objective"],
        "dependencies": json.loads(row["dependencies"] or "[]"),
        "acceptance_criteria": json.loads(row["acceptance_criteria"] or "[]"),
        "status": row["status"],
        "assigned_model": row["assigned_model"],
        "prompt_version": row["prompt_version"],
    }


def list_task_nodes(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM task_nodes WHERE run_id = ? ORDER BY rowid ASC", (run_id,)
    ).fetchall()
    return [_row_to_node(r) for r in rows]


# ---------------------------------------------------------------------------
# Artifacts
# ---------------------------------------------------------------------------

def create_artifact(
    conn: sqlite3.Connection,
    *,
    artifact_id: str,
    run_id: str,
    task_id: str | None,
    author_role: str,
    model: str,
    artifact_type: str,
    content: str,
    claims: Sequence[str] = (),
    evidence_ids: Sequence[str] = (),
    confidence: float | None = None,
) -> None:
    conn.execute(
        "INSERT INTO artifacts (id, run_id, task_id, author_role, model, type, "
        "content, claims, evidence_ids, confidence, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            artifact_id,
            run_id,
            task_id,
            author_role,
            model,
            artifact_type,
            content,
            json.dumps(list(claims), ensure_ascii=False),
            json.dumps(list(evidence_ids), ensure_ascii=False),
            confidence,
            _now_iso(),
        ),
    )
    conn.commit()


def _row_to_artifact(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "run_id": row["run_id"],
        "task_id": row["task_id"],
        "author_role": row["author_role"],
        "model": row["model"],
        "type": row["type"],
        "content": row["content"],
        "claims": json.loads(row["claims"] or "[]"),
        "evidence_ids": json.loads(row["evidence_ids"] or "[]"),
        "confidence": row["confidence"],
        "created_at": row["created_at"],
    }


def list_artifacts(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM artifacts WHERE run_id = ? ORDER BY created_at ASC, rowid ASC",
        (run_id,),
    ).fetchall()
    return [_row_to_artifact(r) for r in rows]
