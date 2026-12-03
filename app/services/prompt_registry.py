"""Effective-prompt resolution.

The effective system prompt for a role is its override (from `role_prompts`) if
present, otherwise the built-in default (app/prompts/defaults.py).

The DB wrappers open their own connection like the other service modules.
"""

from __future__ import annotations

from typing import Any

from app.db import prompt_store as pstore
from app.db.database import get_connection
from app.orchestration.roles import ROLES
from app.prompts.defaults import DEFAULT_PROMPTS, DEFAULT_VERSION


def load_effective_prompts() -> dict[str, tuple[str, str]]:
    """role_id -> (system_prompt, version). Override wins over default."""
    conn = get_connection()
    try:
        overrides = {
            r["role"]: (r["content"], r["version"])
            for r in pstore.list_prompts(conn)
        }
    finally:
        conn.close()

    effective: dict[str, tuple[str, str]] = {}
    for role in ROLES:
        effective[role] = overrides.get(
            role, (DEFAULT_PROMPTS[role], DEFAULT_VERSION)
        )
    return effective


def get_system_prompt(role: str) -> str:
    return load_effective_prompts().get(role, ("", DEFAULT_VERSION))[0]


def effective_list() -> list[dict[str, Any]]:
    """Per-role view for the settings page: effective content + source + default."""
    conn = get_connection()
    try:
        overrides = {r["role"]: r for r in pstore.list_prompts(conn)}
    finally:
        conn.close()

    out: list[dict[str, Any]] = []
    for role, spec in ROLES.items():
        ov = overrides.get(role)
        default = DEFAULT_PROMPTS[role]
        if ov:
            out.append(
                {
                    "role": role,
                    "name": spec.name_zh,
                    "stage": spec.stage.value,
                    "is_candidate": spec.is_candidate,
                    "content": ov["content"],
                    "version": ov["version"],
                    "source": "custom",
                    "updated_at": ov["updated_at"],
                    "default": default,
                }
            )
        else:
            out.append(
                {
                    "role": role,
                    "name": spec.name_zh,
                    "stage": spec.stage.value,
                    "is_candidate": spec.is_candidate,
                    "content": default,
                    "version": DEFAULT_VERSION,
                    "source": "default",
                    "updated_at": None,
                    "default": default,
                }
            )
    return out


def set_prompt(role: str, content: str, version: str | None = None) -> bool:
    """Set/override a single role prompt. Returns False for an unknown role or
    empty content."""
    if role not in ROLES or not isinstance(content, str) or not content.strip():
        return False
    conn = get_connection()
    try:
        pstore.upsert_prompt(
            conn, role=role, content=content, version=version or "custom"
        )
    finally:
        conn.close()
    return True


def reset_prompt(role: str) -> bool:
    """Remove a role's override so it falls back to the default."""
    if role not in ROLES:
        return False
    conn = get_connection()
    try:
        pstore.delete_prompt(conn, role)
    finally:
        conn.close()
    return True
