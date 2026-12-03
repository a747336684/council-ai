"""Conversation-history helpers (network-free, dependency-light).

Kept out of chat_service so the pure prompt-threading logic can be unit-tested
without importing the HTTP client stack.
"""

from __future__ import annotations

from typing import Any


def build_history_preamble(runs: list[dict[str, Any]]) -> str:
    """Prior-turn context for a follow-up question.

    We thread history into the *prompt* (not the DB `user_query`) so a
    conversation reopened from the sidebar keeps its memory without changing
    the orchestrator's signature. All completed prior turns are included in
    full; failed/cancelled/incomplete turns are skipped because they do not have
    a stable final answer to use as context.
    """
    completed = [r for r in runs if (r.get("final_answer") or "").strip()]
    if not completed:
        return ""
    lines: list[str] = ["[对话历史]"]
    for r in completed:
        q = (r.get("user_query") or "").strip()
        a = (r.get("final_answer") or "").strip()
        lines.append(f"用户：{q}")
        lines.append(f"助手：{a}")
    lines.append("")
    lines.append("[当前问题（请结合以上历史继续作答）]")
    lines.append("")
    return "\n".join(lines) + "\n"
