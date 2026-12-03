"""Model registry API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.clients.errors import LLMGatewayError
from app.services.model_registry import get_registry, refresh_model_registry

router = APIRouter(prefix="/api/models", tags=["models"])


def _dump(profiles: list[Any]) -> list[dict[str, Any]]:
    return [p.model_dump(mode="json") for p in profiles]


@router.get("")
def list_models_endpoint() -> dict[str, Any]:
    profiles = get_registry()
    return {"count": len(profiles), "models": _dump(profiles)}


@router.post("/refresh")
async def refresh_models_endpoint() -> dict[str, Any]:
    try:
        profiles = await refresh_model_registry()
    except LLMGatewayError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"探测 LLM Gateway 失败：{exc}",
        ) from exc
    return {"count": len(profiles), "models": _dump(profiles)}
