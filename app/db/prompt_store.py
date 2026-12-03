"""Data-access helpers for role prompt overrides (`role_prompts` table).

Like the other stores, every function takes an explicit sqlite3.Connection so it
is unit-testable against an in-memory database with no app config dependency.
A row here is an OVERRIDE of a role's built-in default prompt; absence means the
default applies.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def upsert_prompt(
    conn: sqlite3.Connection,
    *,
    role: str,
    content: str,
    version: str = "imported",
) -> None:
    conn.execute(
        "INSERT INTO role_prompts (role, content, version, updated_at) "
        "VALUES (?, ?, ?, ?) "
        "ON CONFLICT(role) DO UPDATE SET "
        "content = excluded.content, version = excluded.version, "
        "updated_at = excluded.updated_at",
        (role, content, version, _now_iso()),
    )
    conn.commit()


def _row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "role": row["role"],
        "content": row["content"],
        "version": row["version"],
        "updated_at": row["updated_at"],
    }


def get_prompt(conn: sqlite3.Connection, role: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM role_prompts WHERE role = ?", (role,)
    ).fetchone()
    return _row(row) if row else None


def list_prompts(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM role_prompts").fetchall()
    return [_row(r) for r in rows]


def delete_prompt(conn: sqlite3.Connection, role: str) -> bool:
    """Remove an override (reset the role to its default). Returns True if a row
    was actually deleted."""
    cur = conn.execute("DELETE FROM role_prompts WHERE role = ?", (role,))
    conn.commit()
    return cur.rowcount > 0
