"""Router: heuristic pre-pass + model-backed refinement.

Two layers, both pure (no network/config here; the model call lives in
app/services/orchestrator.py):

1. ``route()`` -- the cheap, deterministic first pass. It guarantees the
   pipeline always has a sane plan even if the model router is slow or refuses,
   and it grades a ``difficulty`` plus the per-role model ``tier`` used by the
   difficulty-tier feature (active for balanced/expert only).
2. ``apply_router_artifact()`` -- merge a model-produced ``router_decision``
   payload onto a heuristic decision, refining difficulty / coding / model tier.
   Council rounds are user-defined (never router-decided), so the router does
   not touch them. Invalid or missing fields silently keep the heuristic value.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from app.models.selection import tier_for_difficulty
from app.schemas.enums import RunMode

# Substrings that hint at a coding task (checked case-insensitively).
_CODE_HINTS: tuple[str, ...] = (
    "code", "function", "class ", "def ", "import ", "bug", "stack trace",
    "traceback", "compile", "api", "script", "regex", "sql",
    "\u4ee3\u7801", "\u51fd\u6570", "\u62a5\u9519", "\u7f16\u8bd1", "\u5b9e\u73b0", "\u7b97\u6cd5", "\u91cd\u6784", "\u811a\u672c", "\u5f02\u5e38", "\u8c03\u8bd5",
)
# Substrings that hint at analytical / open-ended complexity.
_COMPLEX_HINTS: tuple[str, ...] = (
    "compare", "trade-off", "tradeoff", "pros and cons", "design", "strategy",
    "analyze", "evaluate", "step by step", "prove", "why",
    "\u5bf9\u6bd4", "\u6743\u8861", "\u5229\u5f0a", "\u4e3a\u4ec0\u4e48", "\u5206\u6790", "\u8bbe\u8ba1", "\u65b9\u6848", "\u67b6\u6784", "\u8bc4\u4f30",
    "\u8bba\u8bc1", "\u7b56\u7565", "\u8bc1\u660e", "\u53d6\u820d",
)

_VALID_DIFFICULTY: tuple[str, ...] = ("low", "medium", "high", "extreme")
_DIFFICULTY_BY_COMPLEXITY: dict[str, str] = {
    "simple": "low", "moderate": "medium", "complex": "high",
}
# Difficulty -> base candidate count (mode floors applied afterwards).
_CANDS_BY_DIFFICULTY: dict[str, int] = {
    "low": 2, "medium": 3, "high": 4, "extreme": 5,
}


@dataclass(frozen=True)
class RoutingDecision:
    mode: RunMode
    complexity: str  # "simple" | "moderate" | "complex" (legacy heuristic axis)
    is_coding: bool
    candidate_count: int
    rationale: str
    # Blueprint router axis (low|medium|high|extreme).
    difficulty: str = "medium"
    # Tier index into each role's model ladder (0 = preferred model).
    model_tier: int = 0
    # Expert-council outer rounds run in PARALLEL (round r uses each role's
    # model tier r-1). User-defined for council, clamped to [1, 4]; 1 otherwise.
    rounds: int = 1
    # Router's advisory recommendation; never auto-applied (user picks council).
    council_required: bool = False
    # "heuristic" (pre-pass only) or "model" (refined by the Router role).
    source: str = "heuristic"


def _contains_any(haystack_low: str, haystack_raw: str, needles: tuple[str, ...]) -> bool:
    return any(n in haystack_low or n in haystack_raw for n in needles)


def _candidate_count(difficulty: str, mode: RunMode) -> int:
    base = _CANDS_BY_DIFFICULTY.get(difficulty, 3)
    if mode == RunMode.expert:
        base = max(base, 4)
    elif mode == RunMode.expert_council:
        base = max(base, 6)
    return base


MAX_COUNCIL_ROUNDS = 4


def clamp_council_rounds(rounds: int | None) -> int:
    """Clamp a fixed user-requested council round count into [1, MAX].

    ``None`` / invalid values fall back to 1. Auto mode does NOT use this
    helper — see ``rounds_for_difficulty`` + ``route(..., council_rounds="auto")``.
    """
    try:
        n = int(rounds)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1
    return max(1, min(MAX_COUNCIL_ROUNDS, n))


def rounds_for_difficulty(difficulty: str) -> int:
    """Router/auto mapping: difficulty -> parallel council rounds.

    low=2, medium=2, high=3, extreme=4. Auto never picks 1 — a single round
    has no multi-ladder diversity and skips the meta-judge panel.
    """
    d = (difficulty or "").strip().lower()
    if d == "extreme":
        return 4
    if d == "high":
        return 3
    return 2  # low / medium / unknown


def route(
    query: str,
    *,
    requested_mode: RunMode | str | None = None,
    default_mode: RunMode = RunMode.balanced,
    council_rounds: int | str | None = None,
) -> RoutingDecision:
    q = (query or "").strip()
    low = q.lower()
    length = len(q)

    is_coding = _contains_any(low, q, _CODE_HINTS)
    complex_signals = sum(1 for n in _COMPLEX_HINTS if n in low or n in q)

    if length < 40 and complex_signals == 0 and not is_coding:
        complexity = "simple"
    elif length > 400 or complex_signals >= 2 or (is_coding and length > 200):
        complexity = "complex"
    else:
        complexity = "moderate"

    if requested_mode is None:
        mode = default_mode
    elif isinstance(requested_mode, RunMode):
        mode = requested_mode
    else:
        mode = RunMode(requested_mode)

    # Heuristic difficulty: map from complexity, then escalate to "extreme" on
    # strong signals so the council multi-round path can trigger even without a
    # model router.
    difficulty = _DIFFICULTY_BY_COMPLEXITY.get(complexity, "medium")
    if length > 800 or complex_signals >= 4 or (is_coding and complex_signals >= 3):
        difficulty = "extreme"

    # candidate_count keeps the legacy complexity-based mapping so existing
    # budgets are unchanged.
    base = {"simple": 2, "moderate": 3, "complex": 4}[complexity]
    if mode == RunMode.expert:
        base = max(base, 4)
    elif mode == RunMode.expert_council:
        base = max(base, 6)

    council = mode == RunMode.expert_council
    model_tier = tier_for_difficulty(difficulty, council=council)
    # Council rounds: fixed 1-4 from UI, or "auto"/None -> difficulty map.
    # Non-council modes always run exactly one outer round.
    auto_rounds = False
    if council:
        raw = council_rounds
        if raw is None or (isinstance(raw, str) and raw.strip().lower() in ("", "auto")):
            auto_rounds = True
            rounds = rounds_for_difficulty(difficulty)
        else:
            rounds = clamp_council_rounds(raw if not isinstance(raw, str) else raw.strip())
    else:
        rounds = 1

    rationale = (
        f"len={length}, complex_signals={complex_signals}, coding={is_coding} "
        f"=> {complexity}/{difficulty}; mode={mode.value}, candidates={base}, "
        f"tier={model_tier}, rounds={rounds}"
        + (" (auto)" if auto_rounds else "")
    )
    return RoutingDecision(
        mode=mode,
        complexity=complexity,
        is_coding=is_coding,
        candidate_count=base,
        rationale=rationale,
        difficulty=difficulty,
        model_tier=model_tier,
        rounds=rounds,
        council_required=False,
        source="heuristic",
    )


def apply_router_artifact(
    base: RoutingDecision, payload: dict[str, Any] | None
) -> RoutingDecision:
    """Merge a model ``router_decision`` payload onto a heuristic decision.

    The user's selected mode stays authoritative (the router may advise but not
    silently switch modes, and never auto-escalates to council). Difficulty,
    coding-ness, model tier and candidate count are refined from the payload;
    council rounds stay user-defined; anything missing/invalid keeps the
    heuristic value.
    """
    if not payload:
        return base

    difficulty = str(payload.get("difficulty", "")).strip().lower()
    if difficulty not in _VALID_DIFFICULTY:
        difficulty = base.difficulty

    task_class = str(payload.get("task_class", "")).strip().lower()
    is_coding = (
        bool(payload.get("needs_coding_roles"))
        or task_class in ("coding", "debugging")
        or base.is_coding
    )
    council_required = bool(payload.get("expert_council_required"))

    council = base.mode == RunMode.expert_council
    model_tier = tier_for_difficulty(difficulty, council=council)
    # Fixed user rounds stay put. Auto rounds (marked "(auto)" in rationale)
    # re-map when the model router refines difficulty.
    if council and "(auto)" in (base.rationale or ""):
        rounds = rounds_for_difficulty(difficulty)
    else:
        rounds = base.rounds
    candidate_count = _candidate_count(difficulty, base.mode)

    rationale = (
        base.rationale
        + f" | router(model): difficulty={difficulty}, coding={is_coding}, "
        + f"tier={model_tier}, rounds={rounds}, council_required={council_required}"
    )
    return replace(
        base,
        is_coding=is_coding,
        candidate_count=candidate_count,
        difficulty=difficulty,
        model_tier=model_tier,
        rounds=rounds,
        council_required=council_required,
        source="model",
        rationale=rationale,
    )
