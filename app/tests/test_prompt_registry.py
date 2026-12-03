"""Tests for the prompt layer: defaults coverage and DB roundtrip.

Pure-logic + in-memory sqlite only, so this runs in the sandbox without the app
runtime deps.
"""

import sqlite3

from app.db import prompt_store as pstore
from app.orchestration.roles import ROLES
from app.prompts.defaults import DEFAULT_PROMPTS


def _mem_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute(
        "CREATE TABLE role_prompts ("
        "role TEXT PRIMARY KEY, content TEXT NOT NULL, "
        "version TEXT NOT NULL DEFAULT 'imported', updated_at TEXT NOT NULL)"
    )
    return conn


def test_defaults_cover_all_roles() -> None:
    assert set(DEFAULT_PROMPTS) == set(ROLES)
    for role, text in DEFAULT_PROMPTS.items():
        assert isinstance(text, str) and text.strip(), role


def test_synthesizer_default_is_blind() -> None:
    # Blind eval: the synthesizer default must frame candidates as anonymous.
    assert "\u533f\u540d" in DEFAULT_PROMPTS["synthesizer"]
    assert "\u533f\u540d" in DEFAULT_PROMPTS["judge"]


def test_prompt_store_roundtrip() -> None:
    conn = _mem_conn()
    assert pstore.list_prompts(conn) == []
    pstore.upsert_prompt(conn, role="router", content="hello", version="v1")
    got = pstore.get_prompt(conn, "router")
    assert got is not None
    assert got["content"] == "hello"
    assert got["version"] == "v1"
    # upsert updates in place
    pstore.upsert_prompt(conn, role="router", content="world", version="v2")
    assert pstore.get_prompt(conn, "router")["content"] == "world"
    assert len(pstore.list_prompts(conn)) == 1
    # delete resets
    assert pstore.delete_prompt(conn, "router") is True
    assert pstore.get_prompt(conn, "router") is None
    assert pstore.delete_prompt(conn, "router") is False
