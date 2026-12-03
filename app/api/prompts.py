"""Role-prompt management API.

Endpoints:
- GET    /api/prompts            -> per-role effective prompt + source + default
- PUT    /api/prompts/{role}     -> set/override one role's prompt
- DELETE /api/prompts/{role}     -> reset one role to its built-in default
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.core.logging import get_logger
from app.services import prompt_registry as pr

logger = get_logger(__name__)

router = APIRouter(prefix="/api/prompts", tags=["prompts"])


class SetPromptRequest(BaseModel):
    content: str = Field(min_length=1)
    version: str | None = None


@router.get("")
def list_prompts_endpoint() -> dict[str, Any]:
    prompts = pr.effective_list()
    return {"count": len(prompts), "prompts": prompts}


@router.put("/{role}")
def set_prompt_endpoint(role: str, req: SetPromptRequest) -> dict[str, Any]:
    if not pr.set_prompt(role, req.content, req.version):
        raise HTTPException(status_code=404, detail=f"未知角色或内容为空：{role}")
    return {"ok": True, "role": role, "source": "custom"}


@router.delete("/{role}")
def reset_prompt_endpoint(role: str) -> dict[str, Any]:
    if not pr.reset_prompt(role):
        raise HTTPException(status_code=404, detail=f"未知角色：{role}")
    return {"ok": True, "role": role, "source": "default"}
