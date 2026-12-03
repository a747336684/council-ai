"""Tolerant free-text -> typed BaseArtifact parser (blueprint L5).

The upstream restricted text-only LLM gateway returns free text only: no JSON mode, no function
calling, sampling params ignored. So even though GLOBAL_PROTOCOL_v1 demands a
single JSON object, models will sometimes wrap it in ```json fences, prepend a
sentence, or emit slightly malformed JSON. This module makes the machine
contract usable anyway, via extract -> validate -> (one) repair -> fallback:

1. `extract_json_object(text)`  -> best-effort dict from messy text.
2. `parse_artifact(...)`        -> (BaseArtifact | None, error). Never raises.
3. `build_repair_message(...)`  -> a corrective user message to retry ONCE when
                                   parsing/validation failed.
4. On total failure, `parse_artifact` can synthesize a `status=failed`
   BaseArtifact so the DAG always has a valid node (Part 10 #10 / global #2).

This mirrors the philosophy already proven in app/prompts/envelope.py (never
raise on bad model output), extended to the full typed artifact contract.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from pydantic import ValidationError

from app.schemas.artifacts import (
    ArtifactStatus,
    BaseArtifact,
    Failure,
    FailureKind,
    payload_model_for,
)

_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _find_balanced_object(text: str) -> str | None:
    """Return the first balanced {...} block, respecting strings/escapes."""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


def extract_json_object(text: str | None) -> dict[str, Any] | None:
    """Best-effort extraction of a single JSON object from free text."""
    if not text or not text.strip():
        return None
    stripped = text.strip()

    # 1. Whole thing is JSON.
    try:
        obj = json.loads(stripped)
        if isinstance(obj, dict):
            return obj
    except (json.JSONDecodeError, ValueError):
        pass

    # 2. Fenced ```json { ... } ``` block.
    m = _FENCE_RE.search(stripped)
    if m:
        try:
            obj = json.loads(m.group(1))
            if isinstance(obj, dict):
                return obj
        except (json.JSONDecodeError, ValueError):
            pass

    # 3. First balanced {...} block anywhere in the text.
    candidate = _find_balanced_object(stripped)
    if candidate:
        try:
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                return obj
        except (json.JSONDecodeError, ValueError):
            return None
    return None


# Free-text models routinely emit near-miss envelope values. Instead of
# hard-failing the whole node (and burning a repair retry) we normalize the
# BaseArtifact envelope before validation, mirroring the tolerance already
# applied to the typed payloads.
_STATUS_SYNONYMS: dict[str, str] = {
    "ok": "ok", "success": "ok", "successful": "ok", "complete": "ok",
    "completed": "ok", "done": "ok", "finished": "ok", "pass": "ok",
    "passed": "ok", "valid": "ok", "good": "ok", "accept": "ok",
    "accepted": "ok", "approved": "ok",
    "partial": "partial", "partial_success": "partial", "degraded": "partial",
    "incomplete": "partial", "pass_with_caveats": "partial", "caveats": "partial",
    "blocked": "blocked", "block": "blocked", "stuck": "blocked",
    "failed": "failed", "fail": "failed", "failure": "failed", "error": "failed",
    "rejected": "failed", "invalid": "failed",
    "skipped": "skipped", "skip": "skipped", "not_applicable": "skipped",
    "na": "skipped", "n_a": "skipped",
}

_CONF_LEVEL_SYNONYMS: dict[str, str] = {
    "low": "low", "very_low": "low", "minimal": "low", "weak": "low",
    "medium": "medium", "moderate": "medium", "mid": "medium",
    "average": "medium", "normal": "medium",
    "high": "high", "very_high": "high", "strong": "high", "certain": "high",
}


def _norm_key(value: Any) -> str:
    return str(value or "").strip().lower().replace("-", "_").replace(" ", "_")


def _coerce_status(value: Any) -> str:
    return _STATUS_SYNONYMS.get(_norm_key(value), "ok")


def _stringify(item: Any) -> str:
    if isinstance(item, str):
        return item.strip()
    if isinstance(item, dict):
        for k in (
            "text", "claim", "assumption", "note", "message", "description",
            "content", "value", "summary", "issue",
        ):
            v = item.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
        try:
            return json.dumps(item, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(item)
    return str(item)


def _coerce_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, dict)):
        value = [value]
    if not isinstance(value, list):
        return []
    out = [_stringify(x) for x in value if x is not None]
    return [s for s in out if s]


def _coerce_dict_list(value: Any) -> list[dict[str, Any]]:
    """Keep dict items; wrap bare strings so claims/risks/open_questions stay
    a list[dict] without ever hard-failing."""
    if value is None:
        return []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, list):
        return []
    out: list[dict[str, Any]] = []
    for x in value:
        if isinstance(x, dict):
            out.append(x)
        elif isinstance(x, str) and x.strip():
            out.append({"text": x.strip()})
    return out


def _coerce_confidence(value: dict[str, Any]) -> dict[str, Any]:
    conf = dict(value)
    conf["level"] = _CONF_LEVEL_SYNONYMS.get(_norm_key(conf.get("level")), "medium")
    try:
        score = float(conf.get("score", 0.5))
    except (TypeError, ValueError):
        score = 0.5
    conf["score"] = min(1.0, max(0.0, score))
    if not isinstance(conf.get("reason", ""), str):
        conf["reason"] = _stringify(conf.get("reason"))
    return conf


def _coerce_envelope(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize BaseArtifact envelope fields so real free-text model output
    validates instead of hard-failing. Covers the deviations seen in live runs:
    status synonyms ("complete"/"success" -> "ok"), list[str] fields carrying
    objects (assumptions/boundary_notes), off-shape claims/risks/open_questions,
    and malformed confidence/trace/failure blocks."""
    data = dict(data)

    if "status" in data:
        data["status"] = _coerce_status(data.get("status"))

    for key in ("assumptions", "boundary_notes"):
        if key in data:
            data[key] = _coerce_str_list(data.get(key))

    for key in ("claims", "risks", "open_questions"):
        if key in data:
            data[key] = _coerce_dict_list(data.get(key))

    if "confidence" in data:
        conf = data.get("confidence")
        if isinstance(conf, dict):
            data["confidence"] = _coerce_confidence(conf)
        else:
            del data["confidence"]

    if "trace" in data and not isinstance(data.get("trace"), dict):
        del data["trace"]

    if "failure" in data:
        fail = data.get("failure")
        if not isinstance(fail, dict):
            data["failure"] = None
        elif _norm_key(fail.get("kind")) not in {e.value for e in FailureKind}:
            fail = dict(fail)
            fail["kind"] = FailureKind.unknown.value
            data["failure"] = fail

    return data


def _coerce_base_fields(
    raw: dict[str, Any],
    *,
    run_id: str,
    node_id: str,
    role_id: str,
    artifact_type: str,
    artifact_id: str,
) -> dict[str, Any]:
    """Fill required BaseArtifact fields the model likely omitted, then
    normalize the envelope so near-miss values validate."""
    data = dict(raw)
    data.setdefault("artifact_id", artifact_id)
    data.setdefault("run_id", run_id)
    data.setdefault("node_id", node_id)
    data.setdefault("role_id", role_id)
    data.setdefault("artifact_type", artifact_type)
    data.setdefault("created_at", _now_iso())
    data.setdefault("payload", {})
    return _coerce_envelope(data)


def failed_artifact(
    *,
    run_id: str,
    node_id: str,
    role_id: str,
    artifact_type: str,
    artifact_id: str,
    message: str,
    kind: FailureKind = FailureKind.schema_error,
) -> BaseArtifact:
    """A valid BaseArtifact carrying a failure, so the DAG never gets None."""
    return BaseArtifact(
        artifact_id=artifact_id,
        run_id=run_id,
        node_id=node_id,
        role_id=role_id,
        artifact_type=artifact_type,
        status=ArtifactStatus.failed,
        created_at=_now_iso(),
        summary=f"artifact parse/validation failed: {message[:180]}",
        failure=Failure(kind=kind, message=message, recoverable=True),
    )


def parse_artifact(
    text: str | None,
    *,
    run_id: str,
    node_id: str,
    role_id: str,
    artifact_type: str,
    artifact_id: str,
    fallback_on_error: bool = True,
) -> tuple[BaseArtifact | None, str | None]:
    """Parse model text into a validated BaseArtifact. Never raises.

    Returns (artifact, error). On success error is None. On failure, if
    `fallback_on_error` is True, artifact is a status=failed BaseArtifact and
    error holds the reason (so the caller can also trigger one repair retry);
    otherwise artifact is None.
    """
    raw = extract_json_object(text)
    if raw is None:
        err = "no JSON object found in model output"
        art = (
            failed_artifact(
                run_id=run_id, node_id=node_id, role_id=role_id,
                artifact_type=artifact_type, artifact_id=artifact_id, message=err,
            )
            if fallback_on_error
            else None
        )
        return art, err

    data = _coerce_base_fields(
        raw, run_id=run_id, node_id=node_id, role_id=role_id,
        artifact_type=artifact_type, artifact_id=artifact_id,
    )

    # Validate the payload against its typed model when known (tolerant: a
    # payload validation error degrades the base artifact but we keep the raw
    # payload so downstream can still salvage content).
    payload = data.get("payload")
    if not isinstance(payload, dict):
        payload = {}
        data["payload"] = payload

    model = payload_model_for(artifact_type)
    payload_error: str | None = None
    if model is not None:
        try:
            model.model_validate(payload)
        except ValidationError as exc:
            payload_error = f"payload schema mismatch: {exc.errors()[:3]}"

    try:
        artifact = BaseArtifact.model_validate(data)
    except ValidationError as exc:
        err = f"base artifact invalid: {exc.errors()[:3]}"
        art = (
            failed_artifact(
                run_id=run_id, node_id=node_id, role_id=role_id,
                artifact_type=artifact_type, artifact_id=artifact_id, message=err,
            )
            if fallback_on_error
            else None
        )
        return art, err

    return artifact, payload_error


def build_repair_message(artifact_type: str, error: str, previous_text: str) -> str:
    """A single corrective instruction to retry a malformed artifact once."""
    return (
        "Your previous output could not be parsed as a valid "
        f"`{artifact_type}` artifact. Error: {error}. "
        "Reply again with EXACTLY ONE JSON object, no Markdown fences, no prose "
        "before or after it, double-quoted keys, and conforming to the required "
        "schema. Your previous output was:\n\n"
        f"{(previous_text or '').strip()[:4000]}"
    )
