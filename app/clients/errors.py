"""LLM Gateway client exceptions."""

from __future__ import annotations


class LLMGatewayError(Exception):
    """Base error for all LLM Gateway client failures."""


class UpstreamError(LLMGatewayError):
    """Upstream returned an error status or was unreachable after retries."""


class IdentityRefusalError(LLMGatewayError):
    """Upstream kept returning an identity refusal after all retries."""
