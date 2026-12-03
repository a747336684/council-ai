"""Prompt design layer.

`defaults.py` ships a sensible built-in system prompt for every role so the app
works out of the box. Users override them via the settings page / import API,
which persists to the `role_prompts` table; the effective prompt is the override
if present, otherwise the default. See app/services/prompt_registry.py.
"""

from app.prompts.defaults import DEFAULT_PROMPTS, DEFAULT_VERSION

__all__ = ["DEFAULT_PROMPTS", "DEFAULT_VERSION"]
