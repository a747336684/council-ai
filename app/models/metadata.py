"""Static enrichment + spec whitelist for LLM Gateway models.

Rule: ONLY models listed in the architecture spec (architecture spec) are usable.
- If the live /v1/models probe returns a model NOT in SPEC_WHITELIST, it is
  stored in the registry with enabled=False and must not be selected for any
  role.
- When the spec is updated (new models added / old ones removed), update
  SPEC_WHITELIST and METADATA accordingly, then run POST /api/models/refresh.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from app.schemas import ModelProfile
from app.schemas.enums import ModelGroup

_I = ModelGroup.intelligent
_F = ModelGroup.fast

# ---------------------------------------------------------------------------
# Spec-approved model whitelist (Local Edition Spec, section 3, role table)
# Source: architecture role-model matrix
# ---------------------------------------------------------------------------
SPEC_WHITELIST: frozenset[str] = frozenset(
    {
        # Router primary + fallbacks
        "gemini-3.5-flash",
        "gpt-5.4",
        "kimi-k2.6",
        # Planner / Synthesizer
        "opus-4.8",
        # Chief Reasoner + Judge
        "gpt-5.6-sol",
        # Expert B + Code Reviewer
        "sonnet-5",
        # Expert A fallbacks
        "gpt-5.5",
        "gpt-5.2",
        # Expert B fallback + Auditor primary
        "sonnet-4.6",
        # Expert B / C fallback
        "opus-4.6",
        # Expert C primary + Judge fallback
        "gemini-3.1-pro",
        # Chinese/Long Expert primary
        "glm-5.2",
        # First Principles / Critic / Reviewer fallback
        "deepseek-v4-pro",
        # First Principles fallbacks; SpaceXAI 4.5 is also the 4th meta-judge
        "grok-4.3",
        "spacexai-4.5",
        # Module Coder primary + Lead Coder fallback
        "kimi-k2.7-code",
        # Module Coder fallback
        "grok-build-0.1",
        # Critic primary + Judge secondary
        "opus-4.7",
    }
)

# ---------------------------------------------------------------------------
# Display names (Local Edition Spec §3 role table style).
# api_model stays the probe id for selection; display_name is UI-only.
# ---------------------------------------------------------------------------
DISPLAY_NAMES: dict[str, str] = {
    "gemini-3.5-flash": "Gemini 3.5 Flash",
    "gpt-5.4": "GPT-5.4",
    "kimi-k2.6": "Kimi K2.6",
    "opus-4.8": "Opus 4.8",
    "gpt-5.6-sol": "GPT-5.6 Sol",
    "sonnet-5": "Sonnet 5",
    "gpt-5.5": "GPT-5.5",
    "gpt-5.2": "GPT-5.2",
    "sonnet-4.6": "Sonnet 4.6",
    "opus-4.6": "Opus 4.6",
    "gemini-3.1-pro": "Gemini 3.1 Pro",
    "glm-5.2": "GLM 5.2",
    "deepseek-v4-pro": "DeepSeek V4 Pro",
    "grok-4.3": "Grok 4.3",
    "spacexai-4.5": "SpaceXAI 4.5",
    "kimi-k2.7-code": "Kimi K2.7 Code",
    "grok-build-0.1": "Grok Build 0.1",
    "opus-4.7": "Opus 4.7",
}


def display_name_for(api_model: str) -> str:
    """Map an api_model id to the Local Edition Spec display style."""
    return DISPLAY_NAMES.get(api_model, api_model)


# ---------------------------------------------------------------------------
# Static metadata per api_model
# (family, group, intelligence, speed, cost, preferred_roles, fallback_models)
# ---------------------------------------------------------------------------
METADATA: dict[str, tuple[str, ModelGroup, int, int, int, list[str], list[str]]] = {
    # ---- OpenAI ----------------------------------------------------------
    "gpt-5.6-sol": (
        "OpenAI", _I, 10, 4, 8,
        ["chief_reasoner", "planner", "synthesizer", "judge"],
        ["opus-4.8", "gpt-5.5"],
    ),
    "gpt-5.5": (
        "OpenAI", _I, 9, 5, 7,
        ["expert_a", "module_coder", "lead_coder"],
        ["gpt-5.6-sol", "opus-4.8"],
    ),
    "gpt-5.4": (
        "OpenAI", _F, 6, 8, 3,
        ["module_coder", "integrator", "verifier", "router"],
        ["kimi-k2.6", "gpt-5.5"],
    ),
    "gpt-5.2": (
        "OpenAI", _F, 5, 8, 3,
        ["integrator", "expert_a"],
        ["gpt-5.4"],
    ),
    # ---- Anthropic -------------------------------------------------------
    "opus-4.8": (
        "Anthropic", _I, 10, 4, 9,
        ["planner", "lead_coder", "synthesizer", "chief_reasoner"],
        ["gpt-5.6-sol", "sonnet-5"],
    ),
    "sonnet-5": (
        "Anthropic", _I, 9, 6, 6,
        ["expert_b", "code_reviewer", "judge"],
        ["opus-4.7", "opus-4.8"],
    ),
    "opus-4.7": (
        "Anthropic", _I, 9, 5, 7,
        ["critic", "code_reviewer", "judge"],
        ["sonnet-5", "opus-4.6"],
    ),
    "opus-4.6": (
        "Anthropic", _I, 8, 5, 7,
        ["critic", "expert_b", "expert_c"],
        ["opus-4.7"],
    ),
    "sonnet-4.6": (
        "Anthropic", _F, 6, 8, 3,
        ["auditor", "module_coder", "verifier"],
        ["gpt-5.4", "gemini-3.5-flash"],
    ),
    # ---- Gemini ----------------------------------------------------------
    "gemini-3.1-pro": (
        "Gemini", _I, 9, 5, 7,
        ["expert_c", "longform_zh", "judge"],
        ["opus-4.8", "gpt-5.6-sol"],
    ),
    "gemini-3.5-flash": (
        "Gemini", _F, 5, 9, 2,
        ["router", "integrator", "auditor"],
        ["gemini-3.1-pro"],
    ),
    # ---- DeepSeek --------------------------------------------------------
    "deepseek-v4-pro": (
        "DeepSeek", _I, 9, 5, 6,
        ["first_principles", "chief_reasoner", "code_reviewer", "critic"],
        ["gpt-5.6-sol", "opus-4.7"],
    ),
    # ---- Zhipu -----------------------------------------------------------
    "glm-5.2": (
        "Zhipu", _I, 7, 6, 4,
        ["longform_zh", "expert_a"],
        ["kimi-k2.6"],
    ),
    # ---- xAI / Grok ------------------------------------------------------
    # Spec §3: Grok 4.3 is a First Principles fallback only (not a meta-judge).
    "grok-4.3": (
        "xAI", _I, 8, 5, 7,
        ["first_principles"],
        ["deepseek-v4-pro", "spacexai-4.5"],
    ),
    "grok-build-0.1": (
        "xAI", _F, 6, 7, 3,
        ["module_coder"],
        ["gpt-5.4"],
    ),
    # ---- SpaceXAI --------------------------------------------------------
    # Spec §3: SpaceXAI 4.5 is the sole SpaceXAI model on the whitelist and the
    # 4th meta-judge family slot (with OpenAI / Gemini / Anthropic).
    "spacexai-4.5": (
        "SpaceXAI", _I, 8, 5, 6,
        ["first_principles", "judge"],
        ["grok-4.3", "deepseek-v4-pro"],
    ),
    # ---- Moonshot / Kimi -------------------------------------------------
    "kimi-k2.6": (
        "Moonshot", _F, 6, 7, 3,
        ["router", "longform_zh"],
        ["gemini-3.5-flash"],
    ),
    "kimi-k2.7-code": (
        "Moonshot", _I, 8, 6, 5,
        ["module_coder", "lead_coder"],
        ["gpt-5.4", "grok-build-0.1"],
    ),
}


def build_profile(
    api_model: str,
    *,
    available: bool = True,
    last_probe_at: datetime | None = None,
) -> ModelProfile:
    """Build a ModelProfile, enriched with static metadata where known.

    enabled is set to True only when the model is in SPEC_WHITELIST.
    Models outside the whitelist are stored with enabled=False so they do
    not participate in role selection but remain visible in the registry.
    """
    in_spec = api_model in SPEC_WHITELIST
    meta = METADATA.get(api_model)

    if meta is None:
        family = "system" if api_model == "auto" else "unknown"
        return ModelProfile(
            api_model=api_model,
            display_name=display_name_for(api_model),
            provider_family=family,
            enabled=in_spec,
            available=available,
            group=ModelGroup.unknown,
            max_concurrency=1,
            last_probe_at=last_probe_at,
        )

    family, group, intel, speed, cost, roles, fallbacks = meta
    return ModelProfile(
        api_model=api_model,
        display_name=display_name_for(api_model),
        provider_family=family,
        enabled=in_spec,
        available=available,
        group=group,
        intelligence_score=intel,
        speed_score=speed,
        cost_score=cost,
        preferred_roles=list(roles),
        fallback_models=list(fallbacks),
        max_concurrency=1,
        last_probe_at=last_probe_at,
    )


def registry_keep_ids(returned: Iterable[str]) -> set[str]:
    """Ids that should be persisted in the registry.

    Always keep the full spec whitelist (so a spec model temporarily missing
    from a probe is not lost), plus any currently-returned off-spec models
    (kept visible but disabled). Off-spec models that vanish from the probe are
    pruned via dao.delete_missing.
    """
    return set(SPEC_WHITELIST) | set(returned)


def build_registry_profiles(
    returned: Iterable[str],
    *,
    last_probe_at: datetime | None = None,
) -> list[ModelProfile]:
    """Build profiles for the union of spec + returned models.

    Policy:
    - enabled   = model is in the spec whitelist (doc-authoritative).
    - available = model is in the spec whitelist AND returned by the live probe.
    So an off-spec model is always disabled+unavailable; a spec model missing
    from the current probe is enabled but unavailable (won't be selected).
    """
    returned_set = set(returned)
    ids = registry_keep_ids(returned_set)
    profiles: list[ModelProfile] = []
    for mid in sorted(ids):
        available = (mid in SPEC_WHITELIST) and (mid in returned_set)
        profiles.append(
            build_profile(mid, available=available, last_probe_at=last_probe_at)
        )
    return profiles
