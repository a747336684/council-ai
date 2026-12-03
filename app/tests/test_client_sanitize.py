"""Tests for the hardened-client pure helpers."""

from __future__ import annotations

from app.clients.sanitize import (
    FORBIDDEN_PARAMS,
    backoff_delay,
    build_chat_payload,
    flatten_messages_for_gateway,
    is_identity_refusal,
    reinforce_messages,
)


def test_payload_strips_forbidden_params() -> None:
    payload = build_chat_payload(
        model="gpt-5.4",
        messages=[{"role": "user", "content": "hi"}],
        extra={"temperature": 0.9, "max_tokens": 100, "seed": 1, "user_name": "roy"},
    )
    for key in FORBIDDEN_PARAMS:
        assert key not in payload
    assert payload["model"] == "gpt-5.4"
    assert payload["messages"][0]["content"] == "hi"
    # Non-forbidden extras are preserved.
    assert payload["user_name"] == "roy"


def test_flatten_merges_system_into_single_user_turn() -> None:
    # the gateway drops non-user roles, so the protocol + role prompt MUST be
    # folded into the user turn or the model never sees them.
    flat = flatten_messages_for_gateway(
        [
            {"role": "system", "content": "GLOBAL_PROTOCOL_v1 + ROLE_PROMPT"},
            {"role": "user", "content": "AGENT_INVOCATION_JSON"},
        ]
    )
    assert len(flat) == 1
    assert flat[0]["role"] == "user"
    # Order preserved: protocol/role prompt precedes the invocation JSON.
    assert flat[0]["content"].index("GLOBAL_PROTOCOL_v1") < flat[0]["content"].index(
        "AGENT_INVOCATION_JSON"
    )


def test_payload_delivers_protocol_to_proxy() -> None:
    # End-to-end: a system message survives into the wire payload as user text.
    payload = build_chat_payload(
        model="m",
        messages=[
            {"role": "system", "content": "PROTOCOL AND ROLE PROMPT"},
            {"role": "user", "content": "THE INVOCATION"},
        ],
    )
    assert len(payload["messages"]) == 1
    assert payload["messages"][0]["role"] == "user"
    assert "PROTOCOL AND ROLE PROMPT" in payload["messages"][0]["content"]
    assert "THE INVOCATION" in payload["messages"][0]["content"]


def test_web_search_flag() -> None:
    payload = build_chat_payload(model="m", messages=[], use_web_search=True)
    assert payload["use_web_search"] is True


def test_identity_refusal_detection() -> None:
    assert is_identity_refusal("我是工作区助手，只能帮你处理工作区。")
    assert is_identity_refusal("I am a workspace assistant and can only help with your workspace")
    assert not is_identity_refusal("这是快排的实现：def quicksort(): ...")
    assert not is_identity_refusal("")
    assert not is_identity_refusal(None)


def test_reinforce_appends_user_turn() -> None:
    base = [{"role": "user", "content": "do it"}]
    out = reinforce_messages(base)
    assert len(out) == 2
    assert out[-1]["role"] == "user"
    assert base == [{"role": "user", "content": "do it"}]  # input untouched


def test_backoff_within_bounds() -> None:
    for attempt in range(0, 8):
        delay = backoff_delay(attempt, jitter=False)
        assert 0.0 <= delay <= 30.0
    # Retry-After is honored and capped.
    assert backoff_delay(0, retry_after=5) == 5.0
    assert backoff_delay(0, retry_after=999) == 30.0
