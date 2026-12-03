"""TaskNode contract: a node in the run's execution DAG."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.enums import TaskStatus


class TaskNode(BaseModel):
    id: UUID
    run_id: UUID
    role: str
    objective: str
    dependencies: list[UUID] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    status: TaskStatus
    assigned_model: str | None = None
    prompt_version: str | None = None
