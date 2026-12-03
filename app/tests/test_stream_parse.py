"""Tests for streaming chunk parsing (_extract_delta).

Requires httpx (imported transitively by app.clients.gateway); runs on the
deployed machine where dependencies are installed.
"""

from __future__ import annotations

from app.clients.gateway import _extract_delta


def test_extract_openai_streaming_delta() -> None:
    chunk = {"choices": [{"delta": {"content": "Hello"}, "index": 0}]}
    assert _extract_delta(chunk) == "Hello"


def test_extract_full_message_chunk() -> None:
    chunk = {"choices": [{"message": {"content": "Full answer"}, "index": 0}]}
    assert _extract_delta(chunk) == "Full answer"


def test_extract_empty_delta_role_only() -> None:
    chunk = {"choices": [{"delta": {"role": "assistant"}, "index": 0}]}
    assert _extract_delta(chunk) == ""


def test_extract_handles_malformed() -> None:
    assert _extract_delta({}) == ""
    assert _extract_delta({"choices": []}) == ""
    assert _extract_delta({"choices": [None]}) == ""
    assert _extract_delta(None) == ""
