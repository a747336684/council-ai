"""Application configuration loaded from environment / .env.

All runtime configuration comes from environment variables or the .env file.
There are NO hardcoded secrets in the repository.
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

# Single source of truth for the app/build version (shown in /healthz + UI).
APP_VERSION = "1.0.0"


class Settings(BaseSettings):
    """Local Edition settings. See .env.example for documentation."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM Gateway local LLM gateway (no trailing slash). Endpoints live under /v1.
    llm_gateway_base_url: str = "http://127.0.0.1:8787"
    llm_gateway_api_key: str = ""

    # Storage
    sqlite_path: str = "./data/council.db"

    # Debug export: after every run, dump the full conversation (runs, events,
    # task nodes, artifacts) to export_dir as JSON + Markdown for troubleshooting.
    debug_export: bool = True
    export_dir: str = "./data/exports"

    # Concurrency / timeouts. Must be high enough for multi-expert + multi-round
    # parallel council (each in-flight chat holds one slot for the whole call).
    # Raise further if the local restricted text-only LLM gateway has more upstream accounts.
    global_concurrency: int = 12
    request_timeout_sec: int = 180
    max_timeout_sec: int = 300

    # Product
    default_mode: str = "balanced"  # balanced | expert | expert_council
    enable_web_tools: bool = False

    # Orchestration (L4+): multi-agent modes run candidates in parallel and then
    # synthesize. Falls back to the single-model path when < 2 distinct models
    # are usable. Set to False to force single-model answering everywhere.
    enable_orchestration: bool = True

    # Local access
    local_pin: str | None = None
    host: str = "127.0.0.1"
    port: int = 8000


settings = Settings()
