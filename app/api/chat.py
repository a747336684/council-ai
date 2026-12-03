"""Single-model chat API + SSE stream (L2).

Endpoints:
- POST /api/chat                     -> start a run, returns {run_id, ...}
- GET  /api/runs/latest              -> most recent run (browser refresh recovery)
- GET  /api/runs/{run_id}            -> run snapshot (status, final_answer, ...)
- GET  /api/runs/{run_id}/events     -> SSE stream (supports Last-Event-ID resume)
- POST /api/runs/{run_id}/cancel     -> cooperative cancel

The SSE endpoint tails the persisted event log, so a refresh or reconnect with
Last-Event-ID replays exactly the events the client has not seen yet.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.core.config import settings
from app.core.logging import get_logger
from app.db import chat_store as store
from app.db import run_store
from app.db.database import get_connection
from app.services.chat_service import (
    available_models,
    pick_default_model,
    service,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/api", tags=["chat"])

_POLL_INTERVAL_SEC = 0.15


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=20000)
    model: str | None = None
    mode: str | None = None
    # Expert-council only. int 1-4 = fixed parallel rounds; 0 / "auto" / null =
    # router auto-picks rounds from difficulty (never 1). Ignored by other modes.
    council_rounds: int | str | None = None
    # When set to an existing conversation, this run is appended as a follow-up
    # turn (prior turns are threaded into the prompt). Omit to start a new one.
    conversation_id: str | None = None
    # When editing an existing question, replace this run atomically instead of
    # appending a duplicate question/answer pair to the conversation history.
    replace_run_id: str | None = None


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)


def _parse_last_event_id(
    header_value: str | None, query_value: str | None
) -> int:
    raw = header_value or query_value
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except ValueError:
        return 0


def _sse(seq: int, event: dict[str, Any]) -> str:
    return f"id: {seq}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"


@router.post("/chat")
async def create_chat(req: ChatRequest) -> dict[str, str]:
    query = req.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="问题不能为空。")

    model = req.model or pick_default_model()
    if model is None:
        raise HTTPException(
            status_code=409,
            detail="没有可用模型。请先在模型注册表点“刷新模型”。",
        )
    if model not in available_models():
        raise HTTPException(
            status_code=400,
            detail=f"模型 {model!r} 不可用（不在规格白名单或未被探测到）。",
        )

    mode = req.mode or settings.default_mode
    try:
        result = await service.start_chat(
            query=query,
            model=model,
            mode=mode,
            conversation_id=req.conversation_id,
            council_rounds=req.council_rounds,
            replace_run_id=req.replace_run_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    logger.info("chat_started", run_id=result["run_id"], model=model)
    return result


@router.get("/conversations")
def list_conversations_endpoint(
    limit: int = Query(default=200, ge=1, le=500),
) -> dict[str, Any]:
    """Sidebar feed: saved conversations, most-recently-active first."""
    conn = get_connection()
    try:
        return {"conversations": store.list_conversations(conn, limit=limit)}
    finally:
        conn.close()


@router.get("/conversations/{conversation_id}")
def get_conversation_endpoint(conversation_id: str) -> dict[str, Any]:
    """A conversation plus all of its runs (turns), oldest first, so the UI can
    rebuild the whole thread when it is reopened from the sidebar."""
    conn = get_connection()
    try:
        conversation = store.get_conversation(conn, conversation_id)
        if conversation is None:
            raise HTTPException(status_code=404, detail="conversation not found")
        runs = store.list_runs_for_conversation(conn, conversation_id)
    finally:
        conn.close()
    return {"conversation": conversation, "runs": runs}


@router.patch("/conversations/{conversation_id}")
def rename_conversation_endpoint(
    conversation_id: str, req: RenameRequest
) -> dict[str, Any]:
    conn = get_connection()
    try:
        ok = store.rename_conversation(conn, conversation_id, req.title.strip())
    finally:
        conn.close()
    if not ok:
        raise HTTPException(status_code=404, detail="conversation not found")
    return {"renamed": True, "title": req.title.strip()}


@router.delete("/conversations/{conversation_id}")
def delete_conversation_endpoint(conversation_id: str) -> dict[str, Any]:
    conn = get_connection()
    try:
        ok = store.delete_conversation(conn, conversation_id)
    finally:
        conn.close()
    if not ok:
        raise HTTPException(status_code=404, detail="conversation not found")
    return {"deleted": True}


@router.get("/runs/latest")
def latest_run() -> dict[str, Any]:
    conn = get_connection()
    try:
        return {"run": store.get_latest_run(conn)}
    finally:
        conn.close()


@router.get("/runs/{run_id}")
def get_run(run_id: str) -> dict[str, Any]:
    conn = get_connection()
    try:
        run = store.get_run(conn, run_id)
    finally:
        conn.close()
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return {"run": run}


@router.get("/runs/{run_id}/graph")
def run_graph(run_id: str) -> dict[str, Any]:
    """Task nodes + artifacts for a run (used to rebuild the agent view when a
    finished orchestrated run is reopened after refresh)."""
    conn = get_connection()
    try:
        run = store.get_run(conn, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        nodes = run_store.list_task_nodes(conn, run_id)
        artifacts = run_store.list_artifacts(conn, run_id)
    finally:
        conn.close()
    return {"nodes": nodes, "artifacts": artifacts}


@router.get("/runs/{run_id}/export")
def export_run_endpoint(run_id: str) -> dict[str, Any]:
    """Write a full-conversation debug bundle (JSON + Markdown) to disk and
    return the file paths plus the Markdown transcript for quick copy/paste."""
    from app.debug import export as debug_export

    paths = debug_export.export_run(run_id)
    if paths is None:
        raise HTTPException(status_code=404, detail="run not found")
    json_path, md_path = paths
    return {
        "json_path": str(json_path),
        "markdown_path": str(md_path),
        "markdown": md_path.read_text(encoding="utf-8"),
    }


@router.post("/runs/{run_id}/cancel")
def cancel_run(run_id: str) -> dict[str, Any]:
    conn = get_connection()
    try:
        run = store.get_run(conn, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        if run["status"] in store.TERMINAL_STATUSES:
            return {"cancelled": False, "status": run["status"]}
    finally:
        conn.close()
    live = service.request_cancel(run_id)
    return {"cancelled": live, "status": "cancelling" if live else run["status"]}


@router.get("/runs/{run_id}/events")
async def stream_events(
    run_id: str,
    request: Request,
    last_event_id_q: str | None = Query(default=None, alias="last_event_id"),
    last_event_id_h: str | None = Header(default=None, alias="Last-Event-ID"),
) -> StreamingResponse:
    conn0 = get_connection()
    try:
        exists = store.get_run(conn0, run_id) is not None
    finally:
        conn0.close()
    if not exists:
        raise HTTPException(status_code=404, detail="run not found")

    start_seq = _parse_last_event_id(last_event_id_h, last_event_id_q)

    async def event_gen():
        conn = get_connection()
        last = start_seq
        try:
            # Prime the connection so proxies flush headers immediately.
            yield ": stream open\n\n"
            while True:
                if await request.is_disconnected():
                    break
                for seq, event in store.list_events_after(conn, run_id, last):
                    last = seq
                    yield _sse(seq, event)
                run = store.get_run(conn, run_id)
                if run is None:
                    break
                if run["status"] in store.TERMINAL_STATUSES:
                    # Final drain: grab any events written just before the
                    # terminal status flip.
                    for seq, event in store.list_events_after(conn, run_id, last):
                        last = seq
                        yield _sse(seq, event)
                    break
                await asyncio.sleep(_POLL_INTERVAL_SEC)
        finally:
            conn.close()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
