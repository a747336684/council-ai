"""Data-access helpers for the model_profiles table.

Functions take an explicit sqlite3.Connection so they are unit-testable with an
in-memory database (no dependency on app config).
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime

from app.schemas import ModelProfile

# enabled is now managed by the spec whitelist and must be updated on re-probe.
_UPSERT = """
INSERT INTO model_profiles
    (api_model, display_name, provider_family, enabled, available, grp,
     speed_score, intelligence_score, cost_score, capabilities,
     preferred_roles, fallback_models, max_concurrency, last_probe_at,
     consecutive_failures)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(api_model) DO UPDATE SET
    display_name=excluded.display_name,
    provider_family=excluded.provider_family,
    enabled=excluded.enabled,
    available=excluded.available,
    grp=excluded.grp,
    speed_score=excluded.speed_score,
    intelligence_score=excluded.intelligence_score,
    cost_score=excluded.cost_score,
    capabilities=excluded.capabilities,
    preferred_roles=excluded.preferred_roles,
    fallback_models=excluded.fallback_models,
    max_concurrency=excluded.max_concurrency,
    last_probe_at=excluded.last_probe_at
"""


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def upsert_profiles(conn: sqlite3.Connection, profiles: Iterable[ModelProfile]) -> None:
    for p in profiles:
        conn.execute(
            _UPSERT,
            (
                p.api_model,
                p.display_name,
                p.provider_family,
                1 if p.enabled else 0,
                1 if p.available else 0,
                p.group.value,
                p.speed_score,
                p.intelligence_score,
                p.cost_score,
                json.dumps(p.capabilities, ensure_ascii=False),
                json.dumps(p.preferred_roles, ensure_ascii=False),
                json.dumps(p.fallback_models, ensure_ascii=False),
                p.max_concurrency,
                _iso(p.last_probe_at),
                p.consecutive_failures,
            ),
        )
    conn.commit()


def _row_to_profile(row: sqlite3.Row) -> ModelProfile:
    return ModelProfile(
        api_model=row["api_model"],
        display_name=row["display_name"],
        provider_family=row["provider_family"],
        enabled=bool(row["enabled"]),
        available=bool(row["available"]),
        group=row["grp"],
        speed_score=row["speed_score"],
        intelligence_score=row["intelligence_score"],
        cost_score=row["cost_score"],
        capabilities=json.loads(row["capabilities"]),
        preferred_roles=json.loads(row["preferred_roles"]),
        fallback_models=json.loads(row["fallback_models"]),
        max_concurrency=row["max_concurrency"],
        last_probe_at=row["last_probe_at"],
        consecutive_failures=row["consecutive_failures"],
    )


def delete_missing(conn: sqlite3.Connection, keep_ids: Iterable[str]) -> int:
    """Delete registry rows whose api_model is not in keep_ids.

    Returns the number of rows deleted. If keep_ids is empty, clears the table.
    """
    keep = list(dict.fromkeys(keep_ids))  # de-dupe, preserve order
    if not keep:
        cur = conn.execute("DELETE FROM model_profiles")
        conn.commit()
        return cur.rowcount
    placeholders = ",".join("?" for _ in keep)
    cur = conn.execute(
        f"DELETE FROM model_profiles WHERE api_model NOT IN ({placeholders})",
        keep,
    )
    conn.commit()
    return cur.rowcount


def list_profiles(
    conn: sqlite3.Connection,
    *,
    enabled_only: bool = False,
) -> list[ModelProfile]:
    if enabled_only:
        rows = conn.execute(
            "SELECT * FROM model_profiles WHERE enabled=1 "
            "ORDER BY grp DESC, intelligence_score DESC, api_model ASC"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM model_profiles "
            "ORDER BY enabled DESC, grp DESC, intelligence_score DESC, api_model ASC"
        ).fetchall()
    return [_row_to_profile(r) for r in rows]
