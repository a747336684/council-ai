"""Health check endpoint."""

from __future__ import annotations

from fastapi import APIRouter

from app.core.config import APP_VERSION, settings

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    return {
        "status": "ok",
        "service": "council-ai",
        "version": APP_VERSION,
        "default_mode": settings.default_mode,
    }
