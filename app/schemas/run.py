"""Run contract: one execution of the multi-agent pipeline."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.enums import RunMode, RunStatus


class Run(BaseModel):
    id: UUID
    conversation_id: UUID
    mode: RunMode
    status: RunStatus
    user_query: str
    request_limit: int = Field(gt=0, description="Hard cap on model calls this run")
    deadline_at: datetime
    selected_agents: list[str] = Field(default_factory=list)
    final_answer: str | None = None
    created_at: datetime
    updated_at: datetime
