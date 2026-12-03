"""Single-model chat run manager (L2).

A "run" is one question answered by one model. The heavy lifting happens in a
background asyncio task that streams tokens from LLM Gateway and persists every
SSE event to the DB. The HTTP SSE endpoint (see app/api/chat.py) simply tails
the persisted event log, which is what makes browser refresh / reconnect resume
work for free.

Cancellation is cooperative: request_cancel() sets an asyncio.Event that the
streaming loop checks between chunks.

Later phases (L3+) will replace the single-model body with the orchestrator,
but the run/event contract and this manager surface stay the same.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

from app.clients.errors import LLMGatewayError
from app.clients.gateway import LLMGatewayClient
from app.clients.sanitize import is_identity_refusal, reinforce_messages
from app.core.config import settings
from app.core.logging import get_logger
from app.db import chat_store as store
from app.db.database import get_connection
from app.services import orchestrator
from app.services.history import build_history_preamble as _build_history_preamble
from app.services.model_registry import get_registry

# Modes that route through the multi-agent orchestrator (L4+).
_ORCHESTRATED_MODES = frozenset({"balanced", "expert", "expert_council"})

logger = get_logger(__name__)


def available_models() -> list[str]:
    """Model ids that are enabled (in spec) AND available (returned by probe)."""
    return [p.api_model for p in get_registry() if p.enabled and p.available]


def pick_default_model() -> str | None:
    """Pick a snappy default: prefer a fast enabled model, else any enabled."""
    profiles = [p for p in get_registry() if p.enabled and p.available]
    if not profiles:
        return None
    fast = [p for p in profiles if p.group.value == "fast"]
    pool = fast or profiles
    # Deterministic: highest intelligence within the chosen pool, then name.
    pool.sort(key=lambda p: (-(p.intelligence_score or 0), p.api_model))
    return pool[0].api_model


class ChatService:
    """Owns in-memory run tasks + cancel flags for the current process."""

    def __init__(self) -> None:
        self._cancels: dict[str, asyncio.Event] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    # -- lifecycle ---------------------------------------------------------

    async def start_chat(
        self,
        *,
        query: str,
        model: str,
        mode: str,
        conversation_id: str | None = None,
        council_rounds: int | str | None = None,
        replace_run_id: str | None = None,
    ) -> dict[str, str]:
        run_id = str(uuid.uuid4())
        now = datetime.now(timezone.utc)
        deadline = now + timedelta(seconds=settings.request_timeout_sec)

        # Normalize council_rounds: 0 / "auto" / None(on council) -> "auto";
        # 1-4 stay fixed ints. Non-council ignores the value.
        cr: int | str | None = council_rounds
        if mode == "expert_council":
            if cr is None:
                cr = "auto"
            elif isinstance(cr, str) and cr.strip().lower() in ("", "auto"):
                cr = "auto"
            else:
                try:
                    n = int(cr)  # type: ignore[arg-type]
                except (TypeError, ValueError):
                    cr = "auto"
                else:
                    if n <= 0:
                        cr = "auto"
                    else:
                        cr = max(1, min(4, n))

        # Route/plan on the *current* question only (prior turns must not skew
        # routing); history is threaded into the executed prompt below.
        # Multi-agent modes use the orchestrator when it is enabled AND we can
        # field >= 2 distinct candidate models; otherwise fall back to the
        # single-model path (still a valid answer).
        plan = None
        if settings.enable_orchestration and mode in _ORCHESTRATED_MODES:
            plan = orchestrator.build_plan(
                query, mode, council_rounds=cr
            )
            if plan.distinct_model_count < 2:
                plan = None

        orchestrated = plan is not None
        selected_agents = (
            [a.model for a in plan.assignments] if orchestrated else [model]
        )
        # Parallel council runs `rounds` full pipelines plus a <=3-model meta-
        # judge panel and the router pass; size the cap generously so the
        # book-keeping limit never trips a legitimate run.
        if orchestrated:
            rounds = max(1, plan.decision.rounds)
            request_limit = (len(selected_agents) + 8) * rounds + 4
        else:
            request_limit = 1

        conn = get_connection()
        try:
            # Reuse the conversation on a follow-up; otherwise open a new one.
            history_preamble = ""
            replace_target = None
            if conversation_id and store.get_conversation(conn, conversation_id):
                prior_runs = store.list_runs_for_conversation(conn, conversation_id)
                if replace_run_id:
                    replace_target = next(
                        (run for run in prior_runs if run["id"] == replace_run_id),
                        None,
                    )
                    if replace_target is None:
                        raise ValueError("要修改的问题不存在或不属于当前对话。")
                    if replace_target["status"] not in store.TERMINAL_STATUSES:
                        raise ValueError("正在生成的问题暂时不能修改。")
                    # The edited prompt must not see its own obsolete Q&A as
                    # conversational context.
                    prior_runs = [
                        run for run in prior_runs if run["id"] != replace_run_id
                    ]
                history_preamble = _build_history_preamble(
                    prior_runs
                )
            else:
                if replace_run_id:
                    raise ValueError("找不到要修改的问题所属的对话。")
                conversation_id = str(uuid.uuid4())
                store.create_conversation(
                    conn, conversation_id=conversation_id, title=query[:80]
                )
            if replace_target is None:
                store.create_run(
                    conn,
                    run_id=run_id,
                    conversation_id=conversation_id,
                    mode=mode,
                    status="created",
                    user_query=query,
                    request_limit=request_limit,
                    deadline_at=deadline.isoformat(),
                    selected_agents=selected_agents,
                )
            else:
                # Create the replacement at the original turn's timestamp, then
                # remove the obsolete run in the same transaction.  Reopening
                # the conversation therefore shows one Q&A in the same slot.
                try:
                    store.create_run(
                        conn,
                        run_id=run_id,
                        conversation_id=conversation_id,
                        mode=mode,
                        status="created",
                        user_query=query,
                        request_limit=request_limit,
                        deadline_at=deadline.isoformat(),
                        selected_agents=selected_agents,
                        created_at=replace_target["created_at"],
                        commit=False,
                    )
                    deleted = store.delete_run(
                        conn,
                        replace_target["id"],
                        conversation_id=conversation_id,
                        commit=False,
                    )
                    if not deleted:
                        raise ValueError("原问题已发生变化，请刷新后重试。")
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
            store.touch_conversation(conn, conversation_id)
        finally:
            conn.close()

        # The model sees prior turns; the DB still stores the clean question.
        effective_query = (
            history_preamble + query if history_preamble else query
        )

        cancel = asyncio.Event()
        self._cancels[run_id] = cancel
        if orchestrated:
            coro = orchestrator.run_orchestrated(
                run_id=run_id, query=effective_query, plan=plan, cancel=cancel
            )
        else:
            coro = self._execute(
                run_id=run_id, query=effective_query, model=model, cancel=cancel
            )
        task = asyncio.create_task(coro)
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._cleanup(run_id))
        return {
            "run_id": run_id,
            "conversation_id": conversation_id,
            "model": selected_agents[0],
            "mode": mode,
            "orchestrated": "true" if orchestrated else "false",
        }

    def request_cancel(self, run_id: str) -> bool:
        """Signal a running task to stop. Returns True if a live task was found."""
        cancel = self._cancels.get(run_id)
        if cancel is None:
            return False
        cancel.set()
        return True

    def _cleanup(self, run_id: str) -> None:
        self._tasks.pop(run_id, None)
        self._cancels.pop(run_id, None)

    # -- background execution ---------------------------------------------

    async def _execute(
        self, *, run_id: str, query: str, model: str, cancel: asyncio.Event
    ) -> None:
        conn = get_connection()

        def emit(event_type: str, data: dict | None = None) -> None:
            store.append_event(conn, run_id=run_id, event_type=event_type, data=data)

        try:
            emit("run.created", {"query": query, "model": model})
            store.update_run(conn, run_id, status="solving")
            emit("run.stage_changed", {"stage": "solving"})
            emit("agent.started", {"role": "solo", "model": model})

            messages = [{"role": "user", "content": query}]
            full = ""
            async with LLMGatewayClient() as client:
                async for delta in client.chat_stream(messages, model):
                    if cancel.is_set():
                        break
                    full += delta
                    emit("agent.delta", {"text": delta})

                if cancel.is_set():
                    emit("agent.failed", {"reason": "cancelled", "partial": full})
                    emit("run.cancelled", {"partial": full})
                    store.update_run(
                        conn, run_id, status="cancelled", final_answer=full
                    )
                    logger.info("run_cancelled", run_id=run_id, chars=len(full))
                    return

                # Fallback: some upstreams do not honor stream -> one blocking call.
                if not full.strip():
                    logger.info("stream_empty_fallback", run_id=run_id, model=model)
                    full = await client.chat(messages, model)
                    if full:
                        emit("agent.delta", {"text": full})

                # Identity refusal -> reinforced non-stream retry.
                if is_identity_refusal(full):
                    logger.info("identity_refusal_reinforce", run_id=run_id)
                    retry = await client.chat(reinforce_messages(messages), model)
                    if retry and not is_identity_refusal(retry):
                        full = retry
                        emit("agent.delta", {"text": "\n\n" + retry})

            emit("agent.completed", {"role": "solo", "model": model, "chars": len(full)})
            emit("run.completed", {"answer": full})
            store.update_run(conn, run_id, status="completed", final_answer=full)
            logger.info("run_completed", run_id=run_id, chars=len(full))

        except LLMGatewayError as exc:
            emit("agent.failed", {"reason": str(exc)})
            emit("run.failed", {"error": str(exc)})
            store.update_run(conn, run_id, status="failed")
            logger.warning("run_failed_upstream", run_id=run_id, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - defensive: never leave run hanging
            emit("run.failed", {"error": f"internal error: {exc}"})
            store.update_run(conn, run_id, status="failed")
            logger.error("run_failed_internal", run_id=run_id, error=str(exc))
        finally:
            conn.close()


# Process-wide singleton.
service = ChatService()
