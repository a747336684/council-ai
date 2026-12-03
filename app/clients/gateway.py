"""Hardened async client for the local restricted text-only LLM gateway.

Design constraints (from the LLM Gateway capability reference):
- Global concurrency must stay high enough for multi-expert / multi-round
  parallel council. A shared semaphore gates every request; backoff sleeps
  happen OUTSIDE the semaphore so retries do not occupy a concurrency slot.
- Retry on 429 / 5xx / transport errors with exponential backoff + Retry-After.
- Detect identity refusals and retry with a reinforced prompt.
- Never send sampling params the upstream ignores (handled in sanitize).
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any

import httpx

from app.clients.errors import UpstreamError
from app.clients.sanitize import (
    backoff_delay,
    build_chat_payload,
    is_identity_refusal,
    reinforce_messages,
)
from app.core.config import settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def _extract_content(data: Any) -> str:
    try:
        return data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        return ""


def _extract_delta(obj: Any) -> str:
    """Pull incremental text from one streamed chunk.

    Handles both OpenAI streaming shape (choices[].delta.content) and servers
    that send a full message per chunk (choices[].message.content).
    """
    try:
        choice = obj["choices"][0]
    except (KeyError, IndexError, TypeError):
        return ""
    if not isinstance(choice, dict):
        return ""
    delta = choice.get("delta")
    if isinstance(delta, dict) and isinstance(delta.get("content"), str):
        return delta["content"]
    message = choice.get("message")
    if isinstance(message, dict) and isinstance(message.get("content"), str):
        return message["content"]
    return ""


def _parse_retry_after(resp: httpx.Response) -> float | None:
    raw = resp.headers.get("retry-after")
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


class LLMGatewayClient:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        concurrency: int | None = None,
        max_retries: int = 4,
    ) -> None:
        self._base_url = (base_url or settings.llm_gateway_base_url).rstrip("/")
        self._api_key = api_key or settings.llm_gateway_api_key
        cap = int(concurrency if concurrency is not None else settings.global_concurrency)
        self._sem = asyncio.Semaphore(max(1, cap))
        self._sem_cap = max(1, cap)
        self._in_flight = 0
        self._peak_in_flight = 0
        self._in_flight_lock = asyncio.Lock()
        self._max_retries = max_retries
        self._client = httpx.AsyncClient(
            base_url=self._base_url,
            timeout=httpx.Timeout(settings.max_timeout_sec, connect=10.0),
            headers={"Authorization": f"Bearer {self._api_key}"},
        )

    async def _acquire(self) -> None:
        await self._sem.acquire()
        async with self._in_flight_lock:
            self._in_flight += 1
            if self._in_flight > self._peak_in_flight:
                self._peak_in_flight = self._in_flight
            cur, peak, cap = self._in_flight, self._peak_in_flight, self._sem_cap
        logger.info(
            "upstream_slot_acquired",
            in_flight=cur,
            peak=peak,
            cap=cap,
        )

    async def _release(self) -> None:
        async with self._in_flight_lock:
            self._in_flight = max(0, self._in_flight - 1)
            cur, peak, cap = self._in_flight, self._peak_in_flight, self._sem_cap
        self._sem.release()
        logger.info(
            "upstream_slot_released",
            in_flight=cur,
            peak=peak,
            cap=cap,
        )

    async def __aenter__(self) -> LLMGatewayClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_models(self) -> list[dict[str, Any]]:
        data = await self._request_json("GET", "/v1/models")
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return data["data"]
        return []

    async def chat(
        self,
        messages: Sequence[Mapping[str, Any]],
        model: str,
        *,
        use_web_search: bool = False,
        reinforce_on_refusal: bool = True,
    ) -> str:
        current = list(messages)
        content = ""
        for attempt in range(self._max_retries + 1):
            payload = build_chat_payload(
                model=model, messages=current, use_web_search=use_web_search
            )
            data = await self._request_json("POST", "/v1/chat/completions", json=payload)
            content = _extract_content(data)
            if (
                reinforce_on_refusal
                and is_identity_refusal(content)
                and attempt < self._max_retries
            ):
                logger.info("identity_refusal_retry", attempt=attempt, model=model)
                current = reinforce_messages(current)
                await asyncio.sleep(backoff_delay(attempt, jitter=True))
                continue
            return content
        return content

    async def chat_stream(
        self,
        messages: Sequence[Mapping[str, Any]],
        model: str,
        *,
        use_web_search: bool = False,
    ) -> AsyncIterator[str]:
        """Yield text deltas from a streaming /v1/chat/completions call.

        One concurrency slot is held for the whole stream. On an initial
        connection failure we retry with backoff; once bytes start flowing we
        do not retry (a partial answer must not be silently restarted).
        """
        payload = build_chat_payload(
            model=model, messages=messages, use_web_search=use_web_search, stream=True
        )
        for attempt in range(self._max_retries + 1):
            if attempt > 0:
                await asyncio.sleep(backoff_delay(attempt - 1, jitter=True))
            started = False
            acquired = False
            try:
                await self._acquire()
                acquired = True
                async with self._client.stream(
                    "POST", "/v1/chat/completions", json=payload
                ) as resp:
                    if resp.status_code in _RETRYABLE_STATUS:
                        await resp.aread()
                        logger.warning(
                            "stream_retryable",
                            status=resp.status_code,
                            attempt=attempt,
                        )
                        if attempt >= self._max_retries:
                            raise UpstreamError(
                                f"upstream {resp.status_code} after {attempt} retries"
                            )
                        # release before retry/backoff
                        await self._release()
                        acquired = False
                        continue
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        raise UpstreamError(
                            f"upstream {resp.status_code}: {body[:200]!r}"
                        )
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        chunk = line[len("data:") :].strip()
                        if chunk == "[DONE]":
                            return
                        try:
                            obj = json.loads(chunk)
                        except json.JSONDecodeError:
                            continue
                        delta = _extract_delta(obj)
                        if delta:
                            started = True
                            yield delta
                return
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                logger.warning(
                    "stream_transport_error", attempt=attempt, error=str(exc)
                )
                if started or attempt >= self._max_retries:
                    raise UpstreamError(f"transport error: {exc}") from exc
                continue
            finally:
                if acquired:
                    await self._release()

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        json: dict[str, Any] | None = None,
    ) -> Any:
        retry_after: float | None = None
        for attempt in range(self._max_retries + 1):
            if attempt > 0:
                # Backoff sleep is OUTSIDE the semaphore on purpose.
                await asyncio.sleep(backoff_delay(attempt - 1, retry_after))
                retry_after = None

            await self._acquire()
            try:
                try:
                    resp = await self._client.request(method, path, json=json)
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    logger.warning(
                        "upstream_transport_error", attempt=attempt, error=str(exc)
                    )
                    if attempt >= self._max_retries:
                        raise UpstreamError(f"transport error: {exc}") from exc
                    continue
            finally:
                await self._release()

            # Semaphore released before evaluating retry/backoff below.
            if resp.status_code in _RETRYABLE_STATUS:
                retry_after = _parse_retry_after(resp)
                logger.warning(
                    "upstream_retryable", status=resp.status_code, attempt=attempt
                )
                if attempt >= self._max_retries:
                    raise UpstreamError(
                        f"upstream {resp.status_code} after {attempt} retries"
                    )
                continue

            if resp.status_code >= 400:
                raise UpstreamError(f"upstream {resp.status_code}: {resp.text[:200]}")

            return resp.json()

        raise UpstreamError("exhausted retries")
