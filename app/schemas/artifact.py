"""Artifact contract: a blackboard entry produced by an agent or tool."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.enums import ArtifactType


class Artifact(BaseModel):
    id: UUID
    run_id: UUID
    task_id: UUID | None = None
    author_role: str
    model: str
    type: ArtifactType
    content: str
    claims: list[str] = Field(default_factory=list)
    evidence_ids: list[UUID] = Field(default_factory=list)
    confidence: float | None = None
    created_at: datetime
