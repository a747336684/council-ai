"""Structured logging with secret redaction.

Rule: LLM Gateway keys / Authorization headers must never reach the logs.
"""

from __future__ import annotations

import logging
from typing import Any

import structlog

_SENSITIVE_HINTS = ("authorization", "api_key", "apikey", "cookie", "token", "secret")


def _redact_secrets(
    _logger: Any, _method_name: str, event_dict: dict[str, Any]
) -> dict[str, Any]:
    for key in list(event_dict.keys()):
        if any(hint in key.lower() for hint in _SENSITIVE_HINTS):
            event_dict[key] = "***REDACTED***"
    return event_dict


def configure_logging() -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _redact_secrets,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> Any:
    return structlog.get_logger(name)
