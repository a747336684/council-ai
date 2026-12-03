"""L5 orchestrator: drive the full blueprint pipeline for one run.

Milestone 2 replaces the L4 "candidates -> synth" shortcut with the complete
council workflow, executed by the pure engine in app/orchestration/pipeline.py:

    route -> model Router (refine difficulty/tier/rounds) -> build nodes
             (experts + critic [+ reviewer] [+ verifier] + judges
             + synthesizer + auditor)
    -> Pipeline.run():
         experts (isolated, parallel)
         -> critic / code_reviewer
         -> verifier (expert / council)
         -> blind judge panel (anonymized, scored, Borda-aggregated)
         -> synthesizer (blind, streamed Markdown)
         -> final auditor (verdict + <= 1 targeted repair)

This module owns only the I/O boundary: the LLM Gateway client, DB persistence
(runs / task_nodes / artifacts / SSE events), and stage/status bookkeeping. All
of that is injected into the engine via PipelineDeps, which keeps the workflow
logic network-free and unit-testable.

Router (blueprint Part 4):
- A real model-backed Router node runs first and emits a `router_decision`
  artifact. Its grade refines the heuristic decision via apply_router_artifact.
  On any failure we silently keep the heuristic decision.
- Difficulty tiering: in balanced/expert the router's difficulty grade chooses
  each role's model tier (preferred vs. a cheaper ladder candidate). Expert
  council disables tiering (always tier 0 / preferred models) and instead uses
  the router only to decide how many outer rounds to run; round >= 2 restarts
  the whole pipeline from scratch, and multi-round only triggers for EXTREME
  difficulty.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from app.clients.errors import LLMGatewayError
from app.clients.gateway import LLMGatewayClient
from app.clients.sanitize import is_identity_refusal, reinforce_messages
from app.core.logging import get_logger
from app.debug.export import auto_export_run
from app.db import chat_store as store
from app.db import run_store
from app.db.database import get_connection
from app.models.selection import select_judge_models, select_model_for_role
from app.orchestration.assignment import (
    CandidateAssignment,
    assign_candidate_models,
    pick_candidate_roles,
)
from app.orchestration.pipeline import PipelineDeps, PipelineResult, PlanNode, Pipeline
from app.orchestration.roles import get_role
from app.orchestration.router import RoutingDecision, apply_router_artifact, route
from app.prompts.artifact_parser import build_repair_message, parse_artifact
from app.prompts.protocol_v1 import compose_with_invocation
from app.prompts.role_prompts import ROLE_ARTIFACT_TYPE, blueprint_prompt_for_role
from app.schemas.artifacts import ArtifactStatus
from app.schemas.enums import RunMode
from app.schemas.invocation import TaskContext, build_invocation
from app.services.model_registry import get_registry, select_model
from app.services.prompt_registry import load_effective_prompts

logger = get_logger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PlanContext:
    decision: RoutingDecision
    assignments: list[CandidateAssignment]
    synth_model: str | None

    @property
    def distinct_model_count(self) -> int:
        return len({a.model for a in self.assignments})


def build_plan(
    query: str, mode: str, *, council_rounds: int | None = None
) -> PlanContext:
    """Route + assign candidate models (used by chat_service to pick a path).

    Uses the heuristic difficulty tier; the runtime re-assigns once the model
    Router refines the grade. ``council_rounds`` is the user-chosen number of
    parallel expert-council rounds (clamped to [1, 4]); ignored for other modes.
    """
    decision = route(query, requested_mode=mode, council_rounds=council_rounds)
    profiles = get_registry()
    assignments = assign_candidate_models(
        pick_candidate_roles(decision), profiles, tier=decision.model_tier
    )
    synth_model = select_model_for_role("synthesizer", decision.model_tier, profiles) or (
        assignments[0].model if assignments else None
    )
    return PlanContext(decision=decision, assignments=assignments, synth_model=synth_model)


def _model_for(
    role: str,
    tier: int,
    profiles: list,
    fallback: str,
    *,
    exclude: object = (),
) -> str:
    """Pick a ladder model for ``role`` at ``tier``, optionally avoiding used ones.

    ``exclude`` is used so dual judges (and other multi-instance roles) land on
    different models when the pool allows it — Spec §3 requires the judge panel
    to span >= 2 families.
    """
    return (
        select_model_for_role(role, tier, profiles, exclude=exclude) or fallback
    )


def _scoped(run_id: str, node_id: str, round_: int = 1) -> str:
    """Namespace a logical node id to its run (and council round).

    task_nodes.id is a GLOBAL primary key, but the logical node ids (cand-1,
    critic, judge-1, synth, audit, ...) repeat on every run. Prefixing with the
    run's UUID keeps persisted ids unique across runs without a schema change,
    while all in-run logic (deps, ranking, events, graph, DB) shares one id.
    For council round >= 2 (a parallel round) we add an `:r{n}:` segment so
    each round's nodes get distinct persisted ids.
    """
    if round_ > 1:
        return f"{run_id}:r{round_}:{node_id}"
    return f"{run_id}:{node_id}"


def _needs_planning(decision: RoutingDecision) -> bool:
    """Whether to prepend a Planner node.

    The planner decomposes the task into acceptance criteria + a judging rubric
    that every downstream node inherits. It adds one upfront model call, so the
    lightweight fast path (no planner) is kept only for the simplest balanced,
    non-coding tasks; everything else plans first.
    """
    if decision.mode in (RunMode.expert, RunMode.expert_council):
        return True
    if decision.is_coding:
        return True
    return decision.difficulty != "low"


def build_nodes(
    run_id: str,
    decision: RoutingDecision,
    assignments: list[CandidateAssignment],
    profiles: list,
    round_: int = 1,
    tier: int | None = None,
) -> list[PlanNode]:
    """Turn the routing decision + candidate assignments into executable nodes.

    Mirrors app/orchestration/planner.py's DAG shape, but attaches the model
    each node runs on and the blind-judge panel index. Non-candidate roles pick
    their model from the role ladder at ``tier`` when given, else the decision's
    difficulty tier. Parallel council rounds pass the per-round tier (round r ->
    tier r-1). Node ids are run/round-scoped (see _scoped) so they are unique
    across runs and council rounds; deps are built from those same scoped ids to
    stay internally consistent.
    """
    fallback = assignments[0].model if assignments else ""
    tier = decision.model_tier if tier is None else tier
    is_council = decision.mode in (RunMode.expert, RunMode.expert_council)

    def sid(node_id: str) -> str:
        return _scoped(run_id, node_id, round_)

    nodes: list[PlanNode] = []
    # Planner runs first (when the task warrants it). Every candidate depends on
    # it so the experts inherit the objective + acceptance criteria + rubric the
    # planner produces. In council mode each parallel round gets its own planner
    # at that round's tier via the round-scoped id.
    planner_deps: tuple[str, ...] = ()
    if _needs_planning(decision):
        nodes.append(PlanNode(
            sid("planner"), "planner", ROLE_ARTIFACT_TYPE["planner"],
            _model_for("planner", tier, profiles, fallback),
            get_role("planner").name_zh, "planning", (),
        ))
        planner_deps = (sid("planner"),)

    for a in assignments:
        nodes.append(
            PlanNode(
                node_id=sid(a.task_id), role=a.role,
                artifact_type=ROLE_ARTIFACT_TYPE.get(a.role, "expert_candidate"),
                model=a.model, name=a.name, stage="solving",
                depends_on=planner_deps,
            )
        )
    cand_ids = tuple(sid(a.task_id) for a in assignments)

    if decision.is_coding:
        nodes.append(PlanNode(
            sid("review"), "code_reviewer", ROLE_ARTIFACT_TYPE["code_reviewer"],
            _model_for("code_reviewer", tier, profiles, fallback),
            get_role("code_reviewer").name_zh, "critiquing", cand_ids,
        ))
    nodes.append(PlanNode(
        sid("critic"), "critic", ROLE_ARTIFACT_TYPE["critic"],
        _model_for("critic", tier, profiles, fallback),
        get_role("critic").name_zh, "critiquing", cand_ids,
    ))
    if is_council:
        nodes.append(PlanNode(
            sid("verify"), "verifier", ROLE_ARTIFACT_TYPE["verifier"],
            _model_for("verifier", tier, profiles, fallback),
            get_role("verifier").name_zh, "verifying", cand_ids,
        ))
    judge_n = 2 if is_council else 1
    used_judge_models: set[str] = set()
    for j in range(judge_n):
        jm = _model_for(
            "judge", tier, profiles, fallback, exclude=used_judge_models
        )
        if jm:
            used_judge_models.add(jm)
        nodes.append(PlanNode(
            sid(f"judge-{j + 1}"), "judge", ROLE_ARTIFACT_TYPE["judge"],
            jm, get_role("judge").name_zh, "judging", cand_ids, judge_index=j,
        ))
    nodes.append(PlanNode(
        sid("synth"), "synthesizer", ROLE_ARTIFACT_TYPE["synthesizer"],
        _model_for("synthesizer", tier, profiles, fallback),
        get_role("synthesizer").name_zh, "synthesizing", cand_ids,
    ))
    nodes.append(PlanNode(
        sid("audit"), "auditor", ROLE_ARTIFACT_TYPE["auditor"],
        _model_for("auditor", tier, profiles, fallback),
        get_role("auditor").name_zh, "auditing", (sid("synth"),),
    ))
    return nodes


class _GatewayRunner:
    """Runner (pipeline I/O boundary) backed by the hardened LLM Gateway client.

    - Non-streaming nodes (router/critic/judge/auditor/verifier) return a single
      completed text, with an identity-refusal reinforce retry.
    - The streaming node (synthesizer) always uses the stream API and always
      emits agent.delta (so the UI can show live activity).
    - ``main_answer=False`` marks deltas as side-channel (parallel multi-round
      synthesizers). The frontend ignores those for the main answer buffer so
      N streams cannot interleave; meta-judge later emits one replace blob.
    """

    def __init__(
        self,
        client: LLMGatewayClient,
        emit,
        cancel: asyncio.Event,
        *,
        main_answer: bool = True,
    ) -> None:
        self._client = client
        self._emit = emit
        self._cancel = cancel
        self._main_answer = main_answer

    def _delta_payload(self, node: PlanNode, text: str, **extra) -> dict:
        payload = {
            "text": text,
            "task_id": node.node_id,
            "role": node.role,
            "main": self._main_answer,
        }
        payload.update(extra)
        return payload

    async def complete(self, node: PlanNode, messages, *, stream: bool = False) -> str:
        if not stream:
            text = await self._client.chat(list(messages), node.model)
            if is_identity_refusal(text):
                retry = await self._client.chat(reinforce_messages(messages), node.model)
                if retry and not is_identity_refusal(retry):
                    return retry
            return text

        # Always stream + always emit deltas (UI stays live).
        # main=False keeps parallel-round synth text out of the main buffer.
        full = ""
        async for delta in self._client.chat_stream(messages, node.model):
            if self._cancel.is_set():
                break
            full += delta
            self._emit("agent.delta", self._delta_payload(node, delta))
        if self._cancel.is_set():
            return full
        if not full.strip():
            full = await self._client.chat(list(messages), node.model)
            if full:
                self._emit("agent.delta", self._delta_payload(node, full))
        if is_identity_refusal(full):
            retry = await self._client.chat(reinforce_messages(messages), node.model)
            if retry and not is_identity_refusal(retry):
                full = retry
                self._emit(
                    "agent.delta",
                    self._delta_payload(node, "\n\n" + retry),
                )
        return full

async def _run_router_stage(
    runner: _GatewayRunner,
    *,
    run_id: str,
    query: str,
    decision: RoutingDecision,
    profiles: list,
    prompt_for,
    emit,
    on_node_create,
    on_node_status,
    on_artifact,
    cancelled,
) -> dict | None:
    """Run the model-backed Router node -> router_decision payload (or None).

    Never raises. Any failure (no router model, network error, unparseable
    output even after one repair) returns None so the caller keeps the
    heuristic decision -- the blueprint's guaranteed-sane-plan invariant.
    """
    if cancelled():
        return None
    router_model = select_model("router", profiles)
    if not router_model:
        return None

    node = PlanNode(
        node_id=_scoped(run_id, "router"), role="router",
        artifact_type="router_decision", model=router_model,
        name=get_role("router").name_zh, stage="routing",
    )
    on_node_create(node)
    on_node_status(node.node_id, "running")
    emit("agent.started", {
        "task_id": node.node_id, "role": "router", "name": node.name,
        "model": node.model, "stage": "routing",
    })

    inv = build_invocation(
        run_id=run_id, node_id=node.node_id, role_id="router",
        role_name=node.name, artifact_type_required="router_decision",
        mode=decision.mode.value, stage="routing", user_request=query,
        created_at=_now_iso(), task=TaskContext(user_request=query),
    )
    messages = compose_with_invocation(prompt_for("router", 0), inv)

    try:
        raw = await runner.complete(node, messages, stream=False)
    except Exception as exc:  # noqa: BLE001 - router failure must not abort run
        on_node_status(node.node_id, "failed")
        emit("agent.failed", {"task_id": node.node_id, "role": "router",
                              "reason": f"router error: {exc}"[:300]})
        return None

    art, err = parse_artifact(
        raw, run_id=run_id, node_id=node.node_id, role_id="router",
        artifact_type="router_decision", artifact_id=str(uuid.uuid4()),
    )
    if art is None or art.status == ArtifactStatus.failed:
        repair = build_repair_message("router_decision", err or "unparseable", raw)
        try:
            raw2 = await runner.complete(
                node, messages + [{"role": "user", "content": repair}], stream=False
            )
            art2, _ = parse_artifact(
                raw2, run_id=run_id, node_id=node.node_id, role_id="router",
                artifact_type="router_decision", artifact_id=str(uuid.uuid4()),
            )
            if art2 is not None and art2.status != ArtifactStatus.failed:
                art = art2
        except Exception:  # noqa: BLE001 - keep the failed artifact
            pass

    if art is None or art.status == ArtifactStatus.failed:
        on_node_status(node.node_id, "failed")
        emit("agent.failed", {"task_id": node.node_id, "role": "router",
                              "reason": (err or "router parse failed")[:300]})
        return None

    payload = art.payload or {}
    summary = art.summary or payload.get("routing_rationale", "") or "router decision"
    summary = summary if isinstance(summary, str) else str(summary)
    on_node_status(node.node_id, "done")
    on_artifact(node, art, summary)
    emit("agent.completed", {
        "task_id": node.node_id, "role": "router", "name": node.name,
        "model": node.model, "chars": len(summary),
    })
    emit("router.decided", {
        "difficulty": payload.get("difficulty"),
        "task_class": payload.get("task_class"),
        "expert_council_required": payload.get("expert_council_required"),
    })
    return payload


_META_JUDGE_SYSTEM = (
    "You are an impartial evaluator on a multi-agent council's meta-judge "
    "panel. You are given the original user request and ONE candidate final "
    "answer produced by a single council round. Score the candidate's overall "
    "quality -- correctness, completeness, usefulness, and clarity -- on a "
    "0-10 scale where 10 is flawless. Respond with ONLY a compact JSON object "
    "like {\"score\": 7.5} and nothing else."
)


def _parse_score(text: str) -> float | None:
    """Extract a 0-10 numeric score from a judge reply (JSON or bare number)."""
    import json
    import re

    if not text:
        return None
    try:
        obj = json.loads(text.strip())
        if isinstance(obj, dict) and "score" in obj:
            return max(0.0, min(10.0, float(obj["score"])))
    except (ValueError, TypeError):
        pass
    m = re.search(r"-?\d+(?:\.\d+)?", text)
    if not m:
        return None
    try:
        return max(0.0, min(10.0, float(m.group(0))))
    except ValueError:
        return None


async def _resolve_council_rounds(
    client,
    *,
    run_id: str,
    query: str,
    profiles: list,
    results: list[PipelineResult],
    emit,
    on_node_create,
    on_node_status,
    persist_artifact,
    cancelled,
    rng: random.Random,
) -> PipelineResult:
    """Score each parallel round's final answer and keep the best on average.

    The x per-round auditor answers are graded by a 4-family meta-judge panel
    (the strongest usable OpenAI / Gemini / Anthropic / SpaceXAI model from
    Spec §3, see ``select_judge_models``). Every judge scores every answer
    0-10; the answer with the highest average across judges wins. Four
    families matches the max of 4 council rounds. Falls back gracefully to
    the first non-empty answer when no judge is available.
    """
    answers = [
        (i + 1, r) for i, r in enumerate(results) if r.final_answer.strip()
    ]
    if not answers:
        return results[0] if results else PipelineResult(
            final_answer="", status="failed"
        )
    if len(answers) == 1 or cancelled():
        return answers[0][1]

    judge_models = select_judge_models(profiles, rng=rng)
    if not judge_models:
        return answers[0][1]

    emit("council.judging",
         {"rounds": [r for r, _ in answers], "judges": judge_models})

    scores: dict[int, list[float]] = {r: [] for r, _ in answers}
    for ji, model in enumerate(judge_models):
        node = PlanNode(
            node_id=_scoped(run_id, f"meta-judge-{ji + 1}"), role="judge",
            artifact_type="judge_report", model=model,
            name=f"{get_role('judge').name_zh} (\u7ec8\u5ba1)", stage="judging",
        )
        on_node_create(node)
        on_node_status(node.node_id, "running")
        emit("agent.started", {
            "task_id": node.node_id, "role": "judge", "name": node.name,
            "model": node.model, "stage": "judging",
        })
        per_round: dict[int, float] = {}
        for r, res in answers:
            if cancelled():
                break
            messages = [
                {"role": "system", "content": _META_JUDGE_SYSTEM},
                {"role": "user", "content": (
                    f"# User request\n{query}\n\n"
                    f"# Candidate final answer (round {r})\n{res.final_answer}"
                )},
            ]
            try:
                raw = await client.chat(messages, model)
            except Exception:  # noqa: BLE001 - one judge failing must not abort
                continue
            val = _parse_score(raw)
            if val is not None:
                scores[r].append(val)
                per_round[r] = val
        on_node_status(node.node_id, "done")
        summary = "; ".join(
            f"R{r}={per_round[r]:.1f}" for r in sorted(per_round)
        )
        persist_artifact(
            node, artifact_id=str(uuid.uuid4()), artifact_type="judge_report",
            content=summary or "(no scores)", confidence=None,
        )
        emit("agent.completed", {
            "task_id": node.node_id, "role": "judge", "name": node.name,
            "model": node.model, "chars": len(summary),
        })

    def _avg(r: int) -> float:
        vals = scores.get(r, [])
        return sum(vals) / len(vals) if vals else -1.0

    ranked = sorted(answers, key=lambda ra: (_avg(ra[0]), -ra[0]), reverse=True)
    best_round, best_res = ranked[0]
    averages = {r: round(_avg(r), 3) for r, _ in answers}
    emit("council.judged", {
        "winner_round": best_round, "averages": averages,
        "judges": judge_models,
    })
    status = (
        best_res.status if best_res.status in ("completed", "partial")
        else "completed"
    )
    return PipelineResult(
        final_answer=best_res.final_answer, status=status,
        outcomes=best_res.outcomes, ranking=best_res.ranking,
        rounds=len(answers),
    )


async def run_orchestrated(
    *, run_id: str, query: str, plan: PlanContext, cancel: asyncio.Event
) -> None:
    """Execute the full blueprint pipeline for one run."""
    conn = get_connection()
    decision = plan.decision
    assignments = plan.assignments
    profiles = get_registry()
    effective_prompts = load_effective_prompts()
    created_nodes: set[str] = set()

    def emit(event_type: str, data: dict | None = None) -> None:
        store.append_event(conn, run_id=run_id, event_type=event_type, data=data)

    def set_stage(stage: str) -> None:
        try:
            store.update_run(conn, run_id, status=stage)
        except Exception:  # noqa: BLE001 - status bookkeeping must never abort a run
            pass
        emit("run.stage_changed", {"stage": stage})

    def on_node_create(node: PlanNode) -> None:
        if node.node_id in created_nodes:
            return
        created_nodes.add(node.node_id)
        run_store.create_task_node(
            conn, node_id=node.node_id, run_id=run_id, role=node.role,
            objective=f"{get_role(node.role).name_zh}: {query[:100]}",
            status="pending", dependencies=list(node.depends_on),
            assigned_model=node.model, prompt_version="g2-blueprint-1.0",
        )

    def on_node_status(node_id: str, status: str) -> None:
        run_store.update_task_node_status(conn, node_id, status=status)

    def on_artifact(node: PlanNode, artifact, content: str) -> None:
        run_store.create_artifact(
            conn, artifact_id=artifact.artifact_id, run_id=run_id,
            task_id=node.node_id, author_role=node.role, model=node.model,
            artifact_type=artifact.artifact_type, content=content,
            confidence=artifact.confidence.score,
        )
        emit("artifact.created", {
            "task_id": node.node_id, "role": node.role, "name": node.name,
            "model": node.model, "type": artifact.artifact_type,
            "chars": len(content),
        })

    def persist_score_artifact(
        node: PlanNode, *, artifact_id: str, artifact_type: str,
        content: str, confidence: float | None = None,
    ) -> None:
        run_store.create_artifact(
            conn, artifact_id=artifact_id, run_id=run_id, task_id=node.node_id,
            author_role=node.role, model=node.model, artifact_type=artifact_type,
            content=content, confidence=confidence,
        )
        emit("artifact.created", {
            "task_id": node.node_id, "role": node.role, "name": node.name,
            "model": node.model, "type": artifact_type, "chars": len(content),
        })

    def prompt_for(role_id: str, judge_index: int) -> str:
        bp = blueprint_prompt_for_role(role_id, judge_index=judge_index)
        if bp:
            return bp
        return effective_prompts.get(role_id, ("", ""))[0]

    def model_for_retry(node: PlanNode, used_models: set[str]) -> str | None:
        """Pick any different available model for a format retry."""
        alt = select_model_for_role(
            node.role, decision.model_tier, profiles, exclude=used_models
        )
        if alt and alt not in used_models:
            return alt
        for p in profiles:
            if p.enabled and p.available and p.api_model not in used_models:
                return p.api_model
        return None

    try:
        emit("run.created", {
            "query": query,
            "mode": decision.mode.value,
            "complexity": decision.complexity,
            "is_coding": decision.is_coding,
            "candidates": [
                {"task_id": _scoped(run_id, a.task_id), "role": a.role,
                 "name": a.name, "model": a.model, "family": a.family}
                for a in assignments
            ],
        })
        set_stage("routing")

        async with LLMGatewayClient() as client:
            # 1) Model-backed Router first (single-round streaming OK).
            runner = _GatewayRunner(client, emit, cancel, main_answer=True)

            # 1) Model-backed Router: refine the heuristic decision. On any
            #    failure we keep the heuristic decision (guaranteed sane plan).
            #    For council auto-rounds, difficulty refine may also bump rounds.
            router_payload = await _run_router_stage(
                runner, run_id=run_id, query=query, decision=decision,
                profiles=profiles, prompt_for=prompt_for, emit=emit,
                on_node_create=on_node_create, on_node_status=on_node_status,
                on_artifact=on_artifact, cancelled=cancel.is_set,
            )
            if router_payload is not None:
                decision = apply_router_artifact(decision, router_payload)
                # Re-assign candidate models under the (possibly new) difficulty
                # tier. Council always resolves to tier 0 (preferred models).
                assignments = assign_candidate_models(
                    pick_candidate_roles(decision), profiles, tier=decision.model_tier
                )

            emit("run.stage_changed",
                 {"stage": "planning", "rationale": decision.rationale})

            # 2) Council rounds run in PARALLEL via asyncio.gather.
            #    Expert council: user fixed 1-4 OR auto (router difficulty map,
            #    min 2). Every other mode: exactly one round.
            #    Round r uses model ladder tier r-1. Parallel rounds never
            #    re-enter the router. Multi-round still STREAMS every synth
            #    (main=False) so the UI stays live; meta-judge then emits the
            #    winner once into the main answer buffer (replace).
            is_council = decision.mode == RunMode.expert_council
            total_rounds = max(1, int(decision.rounds)) if is_council else 1
            multi = is_council and total_rounds > 1

            emit("council.plan", {
                "mode": decision.mode.value,
                "rounds": total_rounds,
                "parallel": multi,
                "auto": "(auto)" in (decision.rationale or ""),
                "candidates": len(assignments),
            })

            async def _run_round(r: int) -> PipelineResult:
                """Run one council round as an independent async pipeline.

                Important: each round gets its own LLM Gateway client + runner +
                PipelineDeps. The previous implementation shared one runner and
                one client across all rounds; when that client's semaphore or
                HTTP connection path became the bottleneck, rounds appeared to
                execute one after another. Separate per-round clients make the
                outer rounds genuinely concurrent while preserving the same
                modes, roles, prompts, and per-round DAG.
                """
                round_tier = (r - 1) if is_council else decision.model_tier
                round_assign = assign_candidate_models(
                    pick_candidate_roles(decision), profiles, tier=round_tier
                )
                nodes = build_nodes(
                    run_id, decision, round_assign, profiles,
                    round_=r, tier=round_tier,
                )
                emit("council.round_started",
                     {"round": r, "total": total_rounds, "tier": round_tier,
                      "parallel": multi})
                async with LLMGatewayClient() as round_client:
                    round_runner = _GatewayRunner(
                        round_client, emit, cancel, main_answer=not multi
                    )
                    round_deps = PipelineDeps(
                        runner=round_runner, emit=emit, set_stage=set_stage,
                        on_node_create=on_node_create,
                        on_node_status=on_node_status,
                        on_artifact=on_artifact, prompt_for=prompt_for,
                        cancelled=cancel.is_set,
                        model_for_retry=model_for_retry,
                        concurrency=max(1, len(round_assign)),
                        max_repair_rounds=1,
                    )
                    pipe = Pipeline(
                        run_id=run_id, query=query, mode=decision.mode.value,
                        is_coding=decision.is_coding, nodes=nodes,
                        deps=round_deps,
                    )
                    result_one = await pipe.run()
                emit("council.round_finished", {
                    "round": r, "status": result_one.status,
                    "chars": len(result_one.final_answer or ""),
                })
                return result_one

            rounds_run = total_rounds
            result: PipelineResult | None
            if cancel.is_set():
                result = None
            elif total_rounds == 1:
                result = await _run_round(1)
            else:
                # True parallel: schedule all round pipelines before awaiting
                # any of them. This guarantees R1/R2/R3/... start together.
                round_tasks = []
                for r in range(1, total_rounds + 1):
                    emit("council.round_scheduled", {
                        "round": r, "total": total_rounds,
                        "parallel": True,
                    })
                    round_tasks.append(asyncio.create_task(
                        _run_round(r), name=f"council-round-{r}"
                    ))
                round_results = await asyncio.gather(
                    *round_tasks,
                    return_exceptions=False,
                )
                result = await _resolve_council_rounds(
                    client, run_id=run_id, query=query, profiles=profiles,
                    results=list(round_results), emit=emit,
                    on_node_create=on_node_create, on_node_status=on_node_status,
                    persist_artifact=persist_score_artifact,
                    cancelled=cancel.is_set, rng=random.Random(),
                )
                # Publish the winning answer once into the main buffer.
                if result and result.final_answer.strip():
                    emit("agent.delta", {
                        "text": result.final_answer,
                        "main": True,
                        "replace": True,
                        "role": "synthesizer",
                    })
            if result is None:
                result = PipelineResult(final_answer="", status="failed")

        if cancel.is_set():
            emit("run.cancelled", {"partial": result.final_answer})
            store.update_run(
                conn, run_id, status="cancelled",
                final_answer=result.final_answer or None,
            )
            logger.info("run_cancelled", run_id=run_id)
            return

        if result.status == "failed" or not result.final_answer.strip():
            emit("run.failed", {"error": "\u6240\u6709\u5019\u9009\u5747\u5931\u8d25\u6216\u7efc\u5408\u4e3a\u7a7a\u3002"})
            store.update_run(conn, run_id, status="failed")
            logger.warning("run_failed_no_answer", run_id=run_id)
            return

        final_status = "completed" if result.status == "completed" else "partial"
        emit("run.completed", {
            "answer": result.final_answer,
            "status": final_status,
            "rounds": result.rounds,
            "council_rounds": rounds_run,
            "mode": decision.mode.value,
            "parallel": bool(
                decision.mode == RunMode.expert_council and rounds_run > 1
            ),
        })
        store.update_run(
            conn, run_id, status=final_status, final_answer=result.final_answer
        )
        logger.info(
            "run_completed_orchestrated", run_id=run_id,
            candidates=len(assignments), rounds=result.rounds,
            council_rounds=rounds_run, difficulty=decision.difficulty,
            tier=decision.model_tier, router_source=decision.source,
            status=final_status, chars=len(result.final_answer),
        )

    except LLMGatewayError as exc:
        emit("run.failed", {"error": str(exc)})
        store.update_run(conn, run_id, status="failed")
        logger.warning("run_failed_upstream", run_id=run_id, error=str(exc))
    except Exception as exc:  # noqa: BLE001 - never leave a run hanging
        emit("run.failed", {"error": f"internal error: {exc}"})
        store.update_run(conn, run_id, status="failed")
        logger.error("run_failed_internal", run_id=run_id, error=str(exc))
    finally:
        conn.close()
        # Best-effort full-conversation debug export (never breaks a run).
        auto_export_run(run_id)
