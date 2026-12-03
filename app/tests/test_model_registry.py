"""Tests for model metadata + whitelist + profile DAO + role selection."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app.db import model_profiles as dao
from app.models.metadata import (
    SPEC_WHITELIST,
    build_profile,
    build_registry_profiles,
    registry_keep_ids,
)
from app.models.selection import select_model
from app.schemas.enums import ModelGroup

_SCHEMA = Path(__file__).resolve().parent.parent / "db" / "schema.sql"


def _memory_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(_SCHEMA.read_text(encoding="utf-8"))
    return conn


# --- Whitelist ----------------------------------------------------------

def test_whitelist_contains_expected_models() -> None:
    required = {
        "opus-4.8", "gpt-5.6-sol", "sonnet-5", "gemini-3.5-flash",
        "deepseek-v4-pro", "glm-5.2", "kimi-k2.7-code", "grok-build-0.1",
        "grok-4.3", "spacexai-4.5", "kimi-k2.6", "opus-4.7",
    }
    assert required <= SPEC_WHITELIST


def test_whitelist_excludes_non_spec_models() -> None:
    excluded = {"auto", "minimax-m2.5", "gpt-5.4-nano", "haiku-4.5",
                "gemini-2.5-flash", "gemini-3-flash", "gpt-5.4-mini",
                "gpt-5.6-terra"}
    for m in excluded:
        assert m not in SPEC_WHITELIST, f"{m!r} should not be in whitelist"


# --- build_profile ------------------------------------------------------

def test_build_known_spec_model() -> None:
    p = build_profile("opus-4.8", last_probe_at=datetime.now(timezone.utc))
    assert p.provider_family == "Anthropic"
    assert p.group == ModelGroup.intelligent
    assert "planner" in p.preferred_roles
    assert p.intelligence_score == 10
    assert p.enabled is True  # in spec


def test_build_new_spec_model_deepseek() -> None:
    p = build_profile("deepseek-v4-pro")
    assert p.provider_family == "DeepSeek"
    assert p.group == ModelGroup.intelligent
    assert "first_principles" in p.preferred_roles
    assert p.enabled is True


def test_build_non_spec_model_disabled() -> None:
    for mid in ("auto", "minimax-m2.5", "gpt-5.6-terra", "haiku-4.5"):
        p = build_profile(mid)
        assert p.enabled is False, f"{mid!r} should have enabled=False"


# --- DAO ----------------------------------------------------------------

def test_dao_upsert_and_list_roundtrip() -> None:
    conn = _memory_conn()
    now = datetime.now(timezone.utc)
    profiles = [
        build_profile("opus-4.8", last_probe_at=now),
        build_profile("gpt-5.4", last_probe_at=now),
        build_profile("auto", last_probe_at=now),  # not in spec -> enabled=False
    ]
    dao.upsert_profiles(conn, profiles)
    all_p = dao.list_profiles(conn)
    assert {p.api_model for p in all_p} == {"opus-4.8", "gpt-5.4", "auto"}
    enabled_p = dao.list_profiles(conn, enabled_only=True)
    assert {p.api_model for p in enabled_p} == {"opus-4.8", "gpt-5.4"}


def test_dao_upsert_updates_enabled_on_conflict() -> None:
    conn = _memory_conn()
    now = datetime.now(timezone.utc)
    # First insert with enabled=True for an off-spec model (simulate old data).
    conn.execute(
        "INSERT INTO model_profiles "
        "(api_model, display_name, provider_family, enabled, available, grp, "
        " speed_score, intelligence_score, cost_score, capabilities, "
        " preferred_roles, fallback_models, max_concurrency, last_probe_at, "
        " consecutive_failures) "
        "VALUES (?, ?, ?, 1, 1, 'unknown', NULL, NULL, NULL, '[]', '[]', '[]', 1, NULL, 0)",
        ("gpt-5.6-terra", "gpt-5.6-terra", "unknown"),
    )
    conn.commit()
    # Re-probe -> upsert sets enabled=False (not in whitelist).
    dao.upsert_profiles(conn, [build_profile("gpt-5.6-terra", last_probe_at=now)])
    row = conn.execute(
        "SELECT enabled FROM model_profiles WHERE api_model=?", ("gpt-5.6-terra",)
    ).fetchone()
    assert row["enabled"] == 0


# --- Selection ----------------------------------------------------------

def test_select_model_prefers_role() -> None:
    now = datetime.now(timezone.utc)
    profiles = [
        build_profile("opus-4.8", last_probe_at=now),
        build_profile("gpt-5.4", last_probe_at=now),
        build_profile("gemini-3.5-flash", last_probe_at=now),
    ]
    assert select_model("planner", profiles) == "opus-4.8"
    assert select_model("router", profiles) == "gemini-3.5-flash"
    assert select_model("nonexistent_role", profiles) == "opus-4.8"
    assert select_model("planner", []) is None


# --- Registry policy (build_registry_profiles / keep / prune) -----------

def test_registry_keep_ids_union() -> None:
    keep = registry_keep_ids(["opus-4.8", "some-off-spec"])
    assert SPEC_WHITELIST <= keep
    assert "some-off-spec" in keep
    # With nothing returned, keep set is exactly the whitelist.
    assert registry_keep_ids([]) == set(SPEC_WHITELIST)


def test_build_registry_profiles_policy() -> None:
    now = datetime.now(timezone.utc)
    # Live probe returns: 2 spec models, 1 off-spec model.
    # 'opus-4.7' is in spec but NOT returned this probe.
    returned = {"opus-4.8", "gemini-3.5-flash", "gpt-5.6-terra"}
    profiles = {p.api_model: p for p in build_registry_profiles(returned, last_probe_at=now)}

    # Spec + returned -> enabled and available.
    assert profiles["opus-4.8"].enabled is True
    assert profiles["opus-4.8"].available is True
    # Spec but NOT returned -> enabled, but not available (won't be selected).
    assert profiles["opus-4.7"].enabled is True
    assert profiles["opus-4.7"].available is False
    # Off-spec but returned -> disabled and unavailable.
    assert profiles["gpt-5.6-terra"].enabled is False
    assert profiles["gpt-5.6-terra"].available is False


def test_delete_missing_prunes_off_spec() -> None:
    conn = _memory_conn()
    now = datetime.now(timezone.utc)
    returned = {"opus-4.8", "gpt-5.6-terra"}
    dao.upsert_profiles(conn, build_registry_profiles(returned, last_probe_at=now))
    # Both persisted initially.
    assert {"opus-4.8", "gpt-5.6-terra"} <= {p.api_model for p in dao.list_profiles(conn)}
    # Next probe: off-spec model vanished -> pruned; spec models always kept.
    keep = registry_keep_ids(set())  # nothing off-spec returned now
    dao.delete_missing(conn, keep)
    ids = {p.api_model for p in dao.list_profiles(conn)}
    assert "gpt-5.6-terra" not in ids  # pruned
    assert "opus-4.8" in ids  # spec models retained


def test_select_model_skips_disabled() -> None:
    now = datetime.now(timezone.utc)
    off_spec = build_profile("auto", last_probe_at=now)  # enabled=False
    on_spec = build_profile("opus-4.8", last_probe_at=now)  # enabled=True
    result = select_model("planner", [off_spec, on_spec])
    assert result == "opus-4.8"
    # Only disabled -> None.
    assert select_model("planner", [off_spec]) is None
