"""Tests for the prompt layer: defaults, global-protocol composition, output
envelope parsing, and the role_prompts store.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.db import prompt_store as pstore
from app.orchestration.roles import ROLES
from app.prompts.defaults import DEFAULT_PROMPTS
from app.prompts.envelope import parse_envelope
from app.prompts.protocol import (
    GLOBAL_PROTOCOL,
    STRUCTURED_OUTPUT_CONTRACT,
    compose_system,
)

_SCHEMA = Path(__file__).resolve().parents[1] / "db" / "schema.sql"


def _mem_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    return conn


# --- defaults -----------------------------------------------------------

def test_every_role_has_a_default_prompt() -> None:
    assert set(DEFAULT_PROMPTS) == set(ROLES)
    for text in DEFAULT_PROMPTS.values():
        assert isinstance(text, str) and text.strip()


def test_candidate_defaults_carry_independence_guidance() -> None:
    for rid, spec in ROLES.items():
        if spec.is_candidate:
            assert "独立" in DEFAULT_PROMPTS[rid]


# --- global protocol ----------------------------------------------------

def test_compose_prepends_global_protocol() -> None:
    sys = compose_system("你是测试角色。")
    assert GLOBAL_PROTOCOL.strip() in sys
    assert "你是测试角色。" in sys
    assert STRUCTURED_OUTPUT_CONTRACT.strip() not in sys


def test_compose_structured_appends_contract() -> None:
    sys = compose_system("你是测试角色。", structured=True)
    assert STRUCTURED_OUTPUT_CONTRACT.strip() in sys


# --- output envelope ----------------------------------------------------

def test_parse_plain_answer_without_meta() -> None:
    env = parse_envelope("# 标题\n\n正文内容。")
    assert env.answer == "# 标题\n\n正文内容。"
    assert env.claims == []
    assert env.confidence is None


def test_parse_extracts_meta_block() -> None:
    text = (
        "最终答案在这里。\n\n"
        '<<<META\n{"claims": ["A", "B"], "confidence": 0.8, '
        '"assumptions": ["x"], "open_questions": ["y"]}\nMETA'
    )
    env = parse_envelope(text)
    assert env.answer == "最终答案在这里。"
    assert env.claims == ["A", "B"]
    assert env.confidence == 0.8
    assert env.assumptions == ["x"]
    assert env.open_questions == ["y"]


def test_parse_tolerates_malformed_meta() -> None:
    text = "答案。\n<<<META\n{not valid json}\nMETA"
    env = parse_envelope(text)
    assert "答案" in env.answer
    assert env.claims == []


def test_parse_clamps_confidence() -> None:
    env = parse_envelope('ok\n<<<META\n{"confidence": 5}\nMETA')
    assert env.confidence == 1.0


def test_parse_empty_is_safe() -> None:
    assert parse_envelope("").answer == ""
    assert parse_envelope(None).answer == ""


# --- role_prompts store -------------------------------------------------

def test_prompt_store_roundtrip_and_reset() -> None:
    conn = _mem_db()
    pstore.upsert_prompt(conn, role="router", content="custom router", version="v1")
    got = pstore.get_prompt(conn, "router")
    assert got is not None and got["content"] == "custom router"
    pstore.upsert_prompt(conn, role="router", content="v2 text", version="v2")
    assert pstore.get_prompt(conn, "router")["content"] == "v2 text"
    assert len(pstore.list_prompts(conn)) == 1
    assert pstore.delete_prompt(conn, "router") is True
    assert pstore.get_prompt(conn, "router") is None
