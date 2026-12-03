"""Tolerant parser for the structured OUTPUT CONTRACT.

The upstream proxy only returns free text (no function calling, sampling params
ignored), so we cannot rely on strict JSON. This parser therefore:
- extracts a trailing `<<<META { ... } META` block if present, and
- degrades gracefully to answer-only when the block is missing or malformed,
  never raising on bad model output.

Everything before the META block is the Markdown answer.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.schemas.agent_output import AgentEnvelope

# Trailing META block: <<<META { ...json... } META  (JSON is a single flat obj).
_META_RE = re.compile(r"<<<META\s*(\{.*\})\s*META\s*$", re.DOTALL)


def _as_str_list(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(x).strip() for x in value if str(x).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def _as_confidence(value: Any) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, min(1.0, f))


def parse_envelope(text: str | None) -> AgentEnvelope:
    """Parse agent output into an AgentEnvelope; never raises."""
    if not text or not text.strip():
        return AgentEnvelope(answer="")
    stripped = text.strip()

    match = _META_RE.search(stripped)
    if not match:
        return AgentEnvelope(answer=stripped)

    answer = stripped[: match.start()].strip()
    try:
        meta = json.loads(match.group(1))
    except (json.JSONDecodeError, ValueError):
        # Malformed META -> keep the whole thing as the answer.
        return AgentEnvelope(answer=stripped)
    if not isinstance(meta, dict):
        return AgentEnvelope(answer=answer or stripped)

    return AgentEnvelope(
        answer=answer,
        claims=_as_str_list(meta.get("claims")),
        confidence=_as_confidence(meta.get("confidence")),
        assumptions=_as_str_list(meta.get("assumptions")),
        open_questions=_as_str_list(meta.get("open_questions")),
    )
