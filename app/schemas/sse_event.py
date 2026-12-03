"""SSEEvent contract: server-sent event streamed to the browser.

The monotonically increasing `id` supports Last-Event-ID resumption.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field

from app.schemas.enums import SSEEventType


class SSEEvent(BaseModel):
    id: str
    type: SSEEventType
    run_id: UUID
    ts: datetime
    data: dict[str, Any] = Field(default_factory=dict)
