"""ModelProfile contract: registry entry for a LLM Gateway model.

api_model MUST come from the live /v1/models probe, never a display name.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.enums import ModelGroup


class ModelProfile(BaseModel):
    api_model: str
    display_name: str
    provider_family: str
    enabled: bool = True
    available: bool = True
    group: ModelGroup = ModelGroup.unknown
    speed_score: int | None = None
    intelligence_score: int | None = None
    cost_score: int | None = None
    capabilities: list[str] = Field(default_factory=list)
    preferred_roles: list[str] = Field(default_factory=list)
    fallback_models: list[str] = Field(default_factory=list)
    max_concurrency: int | None = None
    last_probe_at: datetime | None = None
    consecutive_failures: int = 0
