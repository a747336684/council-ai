"""Model registry service: probe /v1/models, persist, and select by role.

Availability policy is doc-authoritative (see app/models/metadata.py):
- available = model is in the capability doc AND returned by the live probe.
- enabled   = model is in the capability doc (off-spec models are disabled).
Stale off-spec rows that vanish from the API are pruned on each refresh.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.clients.gateway import LLMGatewayClient
from app.core.logging import get_logger
from app.db import model_profiles as dao
from app.db.database import get_connection
from app.models.metadata import build_registry_profiles, registry_keep_ids
from app.models.selection import select_model
from app.schemas import ModelProfile

logger = get_logger(__name__)

__all__ = ["refresh_model_registry", "get_registry", "select_model"]


async def refresh_model_registry() -> list[ModelProfile]:
    """Probe /v1/models, apply the doc-authoritative policy, and persist."""
    async with LLMGatewayClient() as client:
        raw = await client.list_models()

    now = datetime.now(timezone.utc)
    returned = {m["id"] for m in raw if isinstance(m, dict) and m.get("id")}
    profiles = build_registry_profiles(returned, last_probe_at=now)

    usable = sum(1 for p in profiles if p.available)
    off_spec = sorted(returned - registry_keep_ids([]))
    logger.info(
        "model_probe_complete",
        returned=len(returned),
        usable=usable,
        off_spec=len(off_spec),
        off_spec_models=off_spec,
    )

    conn = get_connection()
    try:
        dao.upsert_profiles(conn, profiles)
        dao.delete_missing(conn, registry_keep_ids(returned))
        return dao.list_profiles(conn)
    finally:
        conn.close()


def get_registry() -> list[ModelProfile]:
    conn = get_connection()
    try:
        return dao.list_profiles(conn)
    finally:
        conn.close()
