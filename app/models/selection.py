"""Pure model-selection logic (no I/O, no network deps).

Role-class aware ranking:
- Latency-sensitive utility roles (router / integrator / auditor / verifier) are
  triage or glue steps whose value comes from being fast and cheap, not from
  peak reasoning. For these we rank role matches by speed first.
- All other roles are reasoning/authoring roles, so we rank by intelligence.
- When no model lists the role, we fall back to the single most intelligent
  usable model regardless of role class (a safe, capable default).
"""

from __future__ import annotations

import random

from app.schemas import ModelProfile

# Roles whose job is triage / routing / glue: prefer a fast, cheap model over a
# heavyweight reasoner. Keep in sync with the fast-lane roles in the registry.
_LATENCY_SENSITIVE_ROLES: frozenset[str] = frozenset(
    {"router", "integrator", "auditor", "verifier"}
)


def select_model(role: str, profiles: list[ModelProfile]) -> str | None:
    """Pick the best enabled+available model for a role.

    Preference: models that list the role, ranked by a role-appropriate key
    (speed for latency-sensitive roles, intelligence otherwise); if no model
    lists the role, fall back to the most intelligent usable model.
    """
    usable = [p for p in profiles if p.enabled and p.available]
    if not usable:
        return None

    matches = [p for p in usable if role in p.preferred_roles]
    if matches:
        if role in _LATENCY_SENSITIVE_ROLES:
            # Fast first, then intelligence, then name for determinism.
            matches.sort(
                key=lambda p: (
                    -(p.speed_score or 0),
                    -(p.intelligence_score or 0),
                    p.api_model,
                )
            )
        else:
            matches.sort(
                key=lambda p: (
                    -(p.intelligence_score or 0),
                    -(p.speed_score or 0),
                    p.api_model,
                )
            )
        return matches[0].api_model

    # No role match: most intelligent usable model wins.
    usable.sort(
        key=lambda p: (-(p.intelligence_score or 0), p.api_model)
    )
    return usable[0].api_model


# --------------------------------------------------------------------------- #
# Role model ladders + difficulty tiers (Local Edition Spec, section 3 table)
#
# Each role has an ordered ladder: index 0 is the role's PREFERRED model, the
# rest are its fallbacks/candidates in priority order. The Router grades a
# task's difficulty and picks a tier index into these ladders, so easy tasks
# spend a cheaper candidate while hard tasks get the preferred model. The
# feature is only active for balanced/expert; expert_council always uses tier 0.
# --------------------------------------------------------------------------- #

ROLE_MODEL_LADDER: dict[str, tuple[str, ...]] = {
    "router": ("gemini-3.5-flash", "gpt-5.4", "kimi-k2.6"),
    "planner": ("opus-4.8", "gpt-5.6-sol", "sonnet-5"),
    "chief_reasoner": ("gpt-5.6-sol", "opus-4.8", "deepseek-v4-pro"),
    "expert_a": ("gpt-5.5", "gpt-5.4", "gpt-5.2"),
    "expert_b": ("sonnet-5", "sonnet-4.6", "opus-4.6"),
    "expert_c": ("gemini-3.1-pro", "gemini-3.5-flash"),
    "longform_zh": ("glm-5.2", "kimi-k2.6"),
    "first_principles": ("deepseek-v4-pro", "grok-4.3", "spacexai-4.5"),
    "lead_coder": ("opus-4.8", "gpt-5.6-sol", "kimi-k2.7-code"),
    "module_coder": ("kimi-k2.7-code", "gpt-5.4", "grok-build-0.1"),
    "code_reviewer": ("sonnet-5", "opus-4.7", "deepseek-v4-pro"),
    "critic": ("opus-4.7", "deepseek-v4-pro", "glm-5.2"),
    "judge": ("gpt-5.6-sol", "opus-4.7", "gemini-3.1-pro"),
    "synthesizer": ("opus-4.8", "gpt-5.6-sol", "sonnet-5"),
    "auditor": ("sonnet-4.6", "gpt-5.4", "gemini-3.5-flash"),
    "verifier": ("sonnet-4.6", "gpt-5.4", "deepseek-v4-pro"),
}

# Task difficulty -> preferred tier index into a role's ladder. Higher
# difficulty spends the stronger (preferred) model; easier tasks fall back to a
# cheaper candidate. Consulted only for balanced/expert (see tier_for_difficulty).
_DIFFICULTY_TIER: dict[str, int] = {
    "low": 2,
    "medium": 1,
    "high": 0,
    "extreme": 0,
}


def tier_for_difficulty(difficulty: str, *, council: bool) -> int:
    """Model-ladder tier for a difficulty grade.

    Council mode disables the difficulty-tier feature and always returns 0 so
    every role runs on its preferred (strongest) model.
    """
    if council:
        return 0
    return _DIFFICULTY_TIER.get((difficulty or "").strip().lower(), 0)


def select_model_for_role(
    role: str,
    tier: int,
    profiles: list[ModelProfile],
    *,
    exclude: object = (),
) -> str | None:
    """Pick a usable model for a role at a difficulty tier.

    Uses the role's ladder: try the requested tier, then cheaper fallbacks, then
    stronger tiers, skipping excluded/unusable models. Degrades to the generic
    role-based selection when the ladder yields nothing (spec section 14
    failure degradation).
    """
    usable_ids = {p.api_model for p in profiles if p.enabled and p.available}
    if not usable_ids:
        return None
    excluded = set(exclude or ())
    ladder = ROLE_MODEL_LADDER.get(role, ())
    if ladder:
        n = len(ladder)
        t = max(0, min(int(tier), n - 1))
        order = list(range(t, n)) + list(range(t - 1, -1, -1))
        for i in order:
            m = ladder[i]
            if m in usable_ids and m not in excluded:
                return m
        # Ladder models all excluded: allow reuse at the best available tier.
        for i in order:
            if ladder[i] in usable_ids:
                return ladder[i]
    # No usable ladder model: generic selection over the exclude-filtered pool.
    pool = [p for p in profiles if p.api_model not in excluded] or list(profiles)
    return select_model(role, pool)


# --------------------------------------------------------------------------- #
# Cross-round meta-judge panel selection
#
# When expert council runs multiple parallel rounds, the per-round final answers
# are scored by a panel made of the STRONGEST usable model from each of four
# provider families (gpt / gemini / opus / SpaceXAI 4.5 -> OpenAI / Gemini /
# Anthropic / SpaceXAI). Chosen only from Local Edition Spec §3 whitelist.
# One model per family, intelligence-ranked with a random tie-break, never
# reused across slots. Four families matches the max of 4 council rounds.
# --------------------------------------------------------------------------- #

JUDGE_PANEL_FAMILIES: tuple[str, ...] = (
    "OpenAI", "Gemini", "Anthropic", "SpaceXAI",
)


def select_judge_models(
    profiles: list[ModelProfile],
    *,
    families: tuple[str, ...] = JUDGE_PANEL_FAMILIES,
    rng: random.Random | None = None,
) -> list[str]:
    """Pick one strongest usable model per provider family for the meta-judge.

    For each family we take the usable (enabled+available) models, keep those
    with the highest intelligence_score, and randomly pick one of them. A model
    already chosen for another family slot is never reused. Families with no
    usable model are skipped, so the result holds at most ``len(families)`` ids.
    """
    picker = rng or random
    usable = [p for p in profiles if p.enabled and p.available]
    chosen: list[str] = []
    for fam in families:
        cands = [
            p for p in usable
            if p.provider_family == fam and p.api_model not in chosen
        ]
        if not cands:
            continue
        top = max((c.intelligence_score or 0) for c in cands)
        best = sorted(
            c.api_model for c in cands if (c.intelligence_score or 0) == top
        )
        chosen.append(picker.choice(best))
    return chosen
