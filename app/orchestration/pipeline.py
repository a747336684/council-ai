"""L5 blueprint pipeline engine (Milestone 2).

This is the runtime that wires the full council workflow onto the typed
contract layer:

    router (already decided) -> planner DAG
        -> experts (isolated, parallel)
        -> critic (+ code_reviewer for coding)
        -> verifier (expert / council only)
        -> judge panel (blind, anonymized, scored)
        -> synthesizer (blind, streamed markdown)
        -> final auditor (verdict + <= 1 targeted repair)

Design for testability + safety:

- The engine is PURE orchestration: all I/O (the LLM Gateway call, DB writes,
  SSE emission) is injected via `PipelineDeps`. That lets the whole staged flow
  run in the sandbox against a fake runner, with no network / config / upstream.
- Internal analytical roles (critic, judge, auditor, verifier) speak the strict
  JSON artifact contract (compose_with_invocation + parse_artifact + one
  repair retry). Every node always yields a valid BaseArtifact, never None.
- The user-facing surface stays Markdown + streaming: experts' displayed text
  is the payload `answer` (fallback: raw), and the synthesizer streams a
  Markdown final answer which we wrap into a `final_answer` BaseArtifact for
  persistence. This is the hybrid decision from the architecture review.
- Blind review: judges and the synthesizer only ever see anonymized, shuffled
  candidate answers (labels C1..Cn); the label->author map never leaves the
  engine.
"""

from __future__ import annotations

import asyncio
import random
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, Protocol

from app.prompts.artifact_parser import build_repair_message, parse_artifact
from app.prompts.protocol_v1 import compose_with_invocation
from app.schemas.artifacts import ArtifactStatus, BaseArtifact
from app.schemas.invocation import (
    InputsContext,
    TaskContext,
    build_invocation,
)

# Registry role ids that produce an independent round-1 candidate answer.
_PLANNER_ROLE = "planner"
_JUDGE_ROLE = "judge"
_SYNTH_ROLE = "synthesizer"
_AUDITOR_ROLE = "auditor"
_CRITIC_ROLE = "critic"
_REVIEWER_ROLE = "code_reviewer"
_VERIFIER_ROLE = "verifier"
_NON_CANDIDATE_ROLES = frozenset(
    {_PLANNER_ROLE, _JUDGE_ROLE, _SYNTH_ROLE, _AUDITOR_ROLE, _CRITIC_ROLE,
     _REVIEWER_ROLE, _VERIFIER_ROLE}
)

_DEFAULT_RUBRIC = {
    "correctness": 0.35,
    "completeness": 0.20,
    "actionability": 0.20,
    "risk_control": 0.15,
    "clarity": 0.10,
}

_SYNTH_MARKDOWN_DIRECTIVE = (
    "For THIS final synthesis node, output ONLY the final user-facing answer in "
    "Markdown. Do NOT output JSON, do NOT wrap it in code fences, and do NOT "
    "expose internal role names, model names, candidate labels, or scores. "
    "Merge the strongest, most correct content and resolve high-severity "
    "critic findings; do not simply copy one candidate."
)

# Layered-fusion decision: the ANSWER chain (experts + synthesizer) speaks
# user-facing Markdown, because the free-text upstream cannot be forced into
# reliable JSON and the candidate text is shown to the user. The REVIEW chain
# (critic / code_reviewer / verifier / judge / auditor) keeps the strict JSON
# contract. This directive puts a candidate node on the Markdown side while
# still giving it the full role prompt.
_CANDIDATE_MARKDOWN_DIRECTIVE = (
    "For THIS node you are producing an INDEPENDENT candidate answer to the "
    "user's question. Answer the user directly and completely in Markdown, in "
    "the user's language. Do NOT output JSON and do NOT wrap the whole answer "
    "in a code fence (use fences only for actual code). Do NOT mention other "
    "candidates, your own role name, model names, or the orchestration. Make "
    "the answer self-contained: fold in key assumptions and important caveats "
    "inline."
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id() -> str:
    return str(uuid.uuid4())


@dataclass(frozen=True)
class PlanNode:
    """One executable node with its model already assigned by the orchestrator."""

    node_id: str
    role: str            # registry role id (app/orchestration/roles.py)
    artifact_type: str   # blueprint artifact_type this node must emit
    model: str = ""
    name: str = ""       # human label (name_zh) for events
    stage: str = "solving"
    depends_on: tuple[str, ...] = ()
    judge_index: int = 0  # 0/1 selects the blind judge panel member


@dataclass
class NodeOutcome:
    node: PlanNode
    status: str                       # "done" | "failed" | "skipped"
    raw_text: str = ""
    artifact: BaseArtifact | None = None
    user_text: str = ""               # cleaned, user-visible text (candidates)
    error: str | None = None


@dataclass
class PipelineResult:
    final_answer: str
    status: str                       # "completed" | "partial" | "failed" | "cancelled"
    outcomes: dict[str, NodeOutcome] = field(default_factory=dict)
    ranking: list[str] = field(default_factory=list)  # candidate node_ids, best first
    rounds: int = 1


class Runner(Protocol):
    """Injected I/O boundary: performs one upstream chat call for a node.

    When ``stream`` is True the implementation is expected to emit incremental
    ``agent.delta`` events itself (it owns the SSE emitter) and return the full
    text. When False it returns the complete text of a single (non-streamed)
    call. Implementations must never raise for an empty answer; they may raise
    for hard upstream/transport failures, which the engine treats as a node
    failure.
    """

    async def complete(
        self,
        node: PlanNode,
        messages: list[dict[str, str]],
        *,
        stream: bool = False,
    ) -> str: ...


@dataclass
class PipelineDeps:
    runner: Runner
    emit: Callable[[str, dict[str, Any]], None]
    set_stage: Callable[[str], None]                       # persist run status + emit stage_changed
    on_node_create: Callable[[PlanNode], None]             # persist a pending task node
    on_node_status: Callable[[str, str], None]             # (node_id, status)
    on_artifact: Callable[[PlanNode, BaseArtifact, str], None]  # persist + emit artifact.created
    prompt_for: Callable[[str, int], str]                  # (role_id, judge_index) -> system prompt
    cancelled: Callable[[], bool]
    # Optional model swap hook for strict JSON roles. When a role repeatedly
    # disobeys the required artifact format, the pipeline may retry that same
    # node on another available model instead of failing the role immediately.
    model_for_retry: Callable[[PlanNode, set[str]], str | None] | None = None
    concurrency: int = 4
    max_repair_rounds: int = 1


class Pipeline:
    """Executes the staged council workflow for one run."""

    def __init__(
        self,
        *,
        run_id: str,
        query: str,
        mode: str,
        is_coding: bool,
        nodes: Sequence[PlanNode],
        deps: PipelineDeps,
        conversation_id: str | None = None,
        acceptance_criteria: Sequence[str] = (),
        rubric: dict[str, float] | None = None,
        rng: random.Random | None = None,
    ) -> None:
        self.run_id = run_id
        self.query = query
        self.mode = mode
        self.is_coding = is_coding
        self.nodes = list(nodes)
        self.deps = deps
        self.conversation_id = conversation_id
        self.acceptance_criteria = list(acceptance_criteria)
        self.rubric = rubric or dict(_DEFAULT_RUBRIC)
        self.rng = rng or random.Random()
        self.outcomes: dict[str, NodeOutcome] = {}
        # Read-only context the Planner produces for the candidate experts
        # (objective + acceptance criteria + constraints). Empty when there is
        # no planner node, so behaviour is unchanged for un-planned runs.
        self._plan_upstream: list[dict[str, Any]] = []

    # -- node categorisation ------------------------------------------------

    def _by_role(self, role: str) -> list[PlanNode]:
        return [n for n in self.nodes if n.role == role]

    @property
    def _candidate_nodes(self) -> list[PlanNode]:
        return [n for n in self.nodes if n.role not in _NON_CANDIDATE_ROLES]

    # -- event helpers ------------------------------------------------------

    def _emit_started(self, node: PlanNode) -> None:
        self.deps.on_node_create(node)
        self.deps.on_node_status(node.node_id, "running")
        self.deps.emit(
            "agent.started",
            {"task_id": node.node_id, "role": node.role, "name": node.name,
             "model": node.model, "stage": node.stage},
        )

    def _emit_completed(self, node: PlanNode, chars: int) -> None:
        self.deps.emit(
            "agent.completed",
            {"task_id": node.node_id, "role": node.role, "name": node.name,
             "model": node.model, "chars": chars},
        )

    def _emit_failed(self, node: PlanNode, reason: str) -> None:
        self.deps.on_node_status(node.node_id, "failed")
        self.deps.emit(
            "agent.failed",
            {"task_id": node.node_id, "role": node.role, "name": node.name,
             "model": node.model, "reason": reason[:300]},
        )

    def _switch_model_for_retry(
        self, node: PlanNode, used_models: set[str], reason: str, attempts: int
    ) -> PlanNode | None:
        """Return the same logical node on a different model, if available.

        Policy: any role-level failure -- transport, 5xx exhaustion, empty
        answer, or artifact-format failure -- may trigger one model swap.
        """
        if not self.deps.model_for_retry:
            return None
        alt_model = self.deps.model_for_retry(node, used_models)
        if not alt_model or alt_model in used_models:
            return None
        used_models.add(alt_model)
        self.deps.emit("agent.model_switched", {
            "task_id": node.node_id,
            "role": node.role,
            "name": node.name,
            "from_model": node.model,
            "to_model": alt_model,
            "reason": (reason or "role failed")[:300],
            "attempts_before_switch": attempts,
        })
        self.deps.on_node_status(node.node_id, "running")
        return replace(node, model=alt_model)

    # -- invocation building ------------------------------------------------

    def _invocation(
        self,
        node: PlanNode,
        *,
        stage: str,
        round_: int = 1,
        upstream: list[dict[str, Any]] | None = None,
        candidates: list[dict[str, Any]] | None = None,
        rubric: dict[str, Any] | None = None,
    ):
        return build_invocation(
            run_id=self.run_id,
            node_id=node.node_id,
            role_id=node.role,
            role_name=node.name,
            artifact_type_required=node.artifact_type,
            mode=self.mode,
            stage=stage,
            user_request=self.query,
            round_=round_,
            # Council supports up to 4 parallel rounds (router.MAX_COUNCIL_ROUNDS).
            max_rounds=4,
            conversation_id=self.conversation_id,
            created_at=_now_iso(),
            depends_on=list(node.depends_on),
            task=TaskContext(
                user_request=self.query,
                acceptance_criteria=list(self.acceptance_criteria),
            ),
            inputs=InputsContext(
                upstream_artifacts=upstream or [],
                candidate_artifacts=candidates or [],
                rubric=rubric,
            ),
        )

    # -- candidate (answer-chain) node -------------------------------------

    def _candidate_messages(self, node: PlanNode) -> list[dict[str, str]]:
        """Blueprint composition for an independent candidate (isolation).

        Follows the Part-0 order GLOBAL_PROTOCOL_v1 + role prompt +
        AGENT_INVOCATION_JSON, exactly like the internal JSON nodes, so every
        role receives the global protocol and its role prompt. The answer
        SURFACE stays Markdown (doc-1 hybrid): we append a Markdown directive
        and flip the invocation's output_contract.must_return_json to False so
        the expert renders/streams Markdown instead of a JSON artifact.
        Experts only ever see the user request + acceptance criteria (carried
        inside the invocation's task) — never other candidates.
        """
        role_body = self.deps.prompt_for(node.role, 0)
        inv = self._invocation(node, stage="solving", upstream=self._plan_upstream)
        inv.output_contract.must_return_json = False
        messages = compose_with_invocation(role_body, inv)
        messages[0]["content"] += "\n\n" + _CANDIDATE_MARKDOWN_DIRECTIVE
        return messages

    def _candidate_answer(self, raw: str | None) -> str:
        """Extract the user-visible answer from a candidate's raw output.

        Fusion / robustness: the answer is expected to be Markdown, but if a
        model still wraps it in a JSON artifact out of habit, salvage the
        `answer` field so the user never sees raw JSON. Otherwise the whole
        text IS the answer.
        """
        text = (raw or "").strip()
        if not text:
            return ""
        looks_json = text.startswith("{") or "```json" in text[:16].lower()
        if looks_json:
            art, _ = parse_artifact(
                text, run_id=self.run_id, node_id="_candidate",
                role_id="candidate", artifact_type="expert_candidate",
                artifact_id=_new_id(), fallback_on_error=False,
            )
            if art is not None and art.status != ArtifactStatus.failed:
                salvaged = _user_text(art, text)
                if salvaged.strip() and salvaged != text:
                    return salvaged
        return text

    async def _run_candidate_node(self, node: PlanNode) -> NodeOutcome:
        """Run one answer-chain candidate. Markdown-first, never raises.

        If the candidate role fails for any reason (transport/upstream error or
        empty answer), retry the same role once on another available model.
        """
        self._emit_started(node)
        messages = self._candidate_messages(node)
        used_models: set[str] = {node.model} if node.model else set()
        active_node = node
        attempts = 0
        raw = ""
        answer = ""
        error: str | None = None

        for pass_idx in range(2):
            try:
                attempts += 1
                raw = await self.deps.runner.complete(active_node, messages, stream=False)
                answer = self._candidate_answer(raw)
                if answer.strip():
                    error = None
                    break
                error = "empty candidate answer"
            except Exception as exc:  # noqa: BLE001 - surfaced as node failure
                raw = ""
                answer = ""
                error = f"runner error: {exc}"

            if pass_idx == 0:
                switched = self._switch_model_for_retry(
                    active_node, used_models, error or "candidate failed", attempts
                )
                if switched is not None:
                    active_node = switched
                    continue
            break

        ok = bool(answer.strip())
        art = BaseArtifact(
            artifact_id=_new_id(), run_id=self.run_id, node_id=node.node_id,
            role_id=node.role, artifact_type=node.artifact_type,
            status=ArtifactStatus.ok if ok else ArtifactStatus.failed,
            created_at=_now_iso(),
            summary=(answer[:180] if ok else (error or "empty candidate answer")),
            payload={"answer": answer, "answer_format": "markdown"},
        )
        status = "done" if ok else "failed"
        self.deps.on_node_status(node.node_id, status)
        self.deps.on_artifact(active_node, art, answer)
        if ok:
            self._emit_completed(active_node, len(answer))
        else:
            self._emit_failed(active_node, error or "empty candidate answer")
        outcome = NodeOutcome(
            node=active_node, status=status, raw_text=raw or "",
            artifact=art, user_text=answer, error=error,
        )
        self.outcomes[node.node_id] = outcome
        return outcome

    # -- generic JSON (contract) node --------------------------------------

    async def _json_attempt(
        self,
        node: PlanNode,
        base_messages: list[dict[str, str]],
    ) -> tuple[str, BaseArtifact | None, str | None, int]:
        """Run one strict-JSON model with initial + one repair attempt.

        Returns (raw, artifact, error, attempts). The current policy is two
        attempts per model for JSON-only roles: the original call, then one
        format-repair call if parsing/validation failed.
        """
        attempts = 0
        raw = ""
        try:
            attempts += 1
            raw = await self.deps.runner.complete(node, base_messages, stream=False)
        except Exception as exc:  # noqa: BLE001 - surfaced as node failure
            return "", None, f"runner error: {exc}", attempts

        art, err = parse_artifact(
            raw, run_id=self.run_id, node_id=node.node_id, role_id=node.role,
            artifact_type=node.artifact_type, artifact_id=_new_id(),
        )
        if art is not None and art.status != ArtifactStatus.failed:
            return raw, art, err, attempts

        repair = build_repair_message(node.artifact_type, err or "unparseable", raw)
        try:
            attempts += 1
            raw2 = await self.deps.runner.complete(
                node, base_messages + [{"role": "user", "content": repair}],
                stream=False,
            )
            art2, err2 = parse_artifact(
                raw2, run_id=self.run_id, node_id=node.node_id, role_id=node.role,
                artifact_type=node.artifact_type, artifact_id=_new_id(),
            )
            if art2 is not None and art2.status != ArtifactStatus.failed:
                return raw2, art2, err2, attempts
            return raw2, art2 or art, err2 or err, attempts
        except Exception as exc:  # noqa: BLE001 - keep first failed artifact
            return raw, art, f"repair runner error: {exc}", attempts

    async def _run_json_node(self, node: PlanNode, invocation) -> NodeOutcome:
        """Run one strict-JSON node with repair, then model-swap fallback.

        Current behavior:
        - model A: initial call + 1 repair call (2 attempts total)
        - if still malformed/failed and another model is available:
          model B: initial call + 1 repair call (2 more attempts)
        So a format-disobedient role gets up to 4 total calls before failure.
        """
        self._emit_started(node)
        base_messages = compose_with_invocation(
            self.deps.prompt_for(node.role, node.judge_index), invocation
        )

        used_models: set[str] = {node.model} if node.model else set()
        active_node = node
        raw, art, err, attempts = await self._json_attempt(active_node, base_messages)

        if art is None or art.status == ArtifactStatus.failed:
            switched = self._switch_model_for_retry(
                node, used_models, err or "artifact parse/validation failed", attempts
            )
            if switched is not None:
                active_node = switched
                raw, art, err, attempts2 = await self._json_attempt(active_node, base_messages)
                attempts += attempts2

        if art is None:
            self._emit_failed(active_node, err or "parse failed")
            outcome = NodeOutcome(
                node=active_node, status="failed", raw_text=raw,
                error=err or "parse failed",
            )
            self.outcomes[node.node_id] = outcome
            return outcome

        user_text = _user_text(art, raw)
        status = "done" if art.status != ArtifactStatus.failed else "failed"
        self.deps.on_node_status(node.node_id, status)
        self.deps.on_artifact(active_node, art, user_text)
        if status == "done":
            self._emit_completed(active_node, len(user_text))
        else:
            self._emit_failed(active_node, art.summary or err or "failed artifact")
        outcome = NodeOutcome(
            node=active_node, status=status, raw_text=raw, artifact=art,
            user_text=user_text, error=err,
        )
        self.outcomes[node.node_id] = outcome
        return outcome

    # -- stages -------------------------------------------------------------

    async def _stage_plan(self) -> None:
        """Run the Planner first: derive acceptance criteria, a judging rubric
        and objective/constraints that every downstream node inherits.

        Optional and non-fatal (guaranteed-sane-plan invariant): if no planner
        node is present, or it fails/parses empty, the pipeline silently keeps
        the router's defaults and the run proceeds exactly as before.
        """
        planners = self._by_role(_PLANNER_ROLE)
        if not planners or self.deps.cancelled():
            return
        self.deps.set_stage("planning")
        node = planners[0]
        inv = self._invocation(node, stage="planning")
        oc = await self._run_json_node(node, inv)
        if oc.status != "done" or oc.artifact is None:
            return
        payload = oc.artifact.payload or {}

        # Acceptance criteria override the (usually empty) defaults for ALL
        # later nodes, because _invocation carries self.acceptance_criteria.
        criteria = _plan_criteria(payload.get("acceptance_criteria"))
        if criteria:
            self.acceptance_criteria = criteria
        # Adopt the planner's rubric only when it is a valid weight map.
        rubric = _plan_rubric(payload.get("rubric"))
        if rubric:
            self.rubric = rubric
        # Hand the independent experts the objective + constraints as read-only
        # upstream context (they still never see each other).
        objective = _stringify(
            payload.get("objective") or payload.get("user_visible_goal") or ""
        )
        constraints = _plan_str_list(payload.get("constraints"))
        plan_ctx: dict[str, Any] = {"artifact_type": "plan_dag"}
        if objective:
            plan_ctx["objective"] = objective
        if criteria:
            plan_ctx["acceptance_criteria"] = criteria
        if constraints:
            plan_ctx["constraints"] = constraints
        if len(plan_ctx) > 1:
            self._plan_upstream = [plan_ctx]

    async def _stage_solving(self) -> list[NodeOutcome]:
        self.deps.set_stage("solving")
        sem = asyncio.Semaphore(max(1, self.deps.concurrency))
        cands = self._candidate_nodes

        async def one(node: PlanNode) -> NodeOutcome:
            async with sem:
                if self.deps.cancelled():
                    return NodeOutcome(node=node, status="skipped")
                # Isolation: experts see only the user request + criteria, and
                # answer in Markdown (answer chain, not the JSON contract).
                return await self._run_candidate_node(node)

        results = await asyncio.gather(*(one(n) for n in cands))
        return list(results)

    def _candidate_summaries(self) -> list[dict[str, Any]]:
        """Non-anonymized candidate view for the critic (may see roles)."""
        out = []
        for n in self._candidate_nodes:
            oc = self.outcomes.get(n.node_id)
            if oc and oc.status == "done" and oc.user_text.strip():
                out.append({
                    "artifact_id": n.node_id, "role": n.role,
                    "answer": oc.user_text,
                })
        return out

    async def _stage_critique(self) -> None:
        critics = self._by_role(_CRITIC_ROLE)
        if self.is_coding:
            critics = self._by_role(_REVIEWER_ROLE) + critics
        if not critics:
            return
        self.deps.set_stage("critiquing")
        cand = self._candidate_summaries()
        if not cand:
            return
        for node in critics:
            if self.deps.cancelled():
                return
            inv = self._invocation(node, stage="critiquing", candidates=cand)
            await self._run_json_node(node, inv)

    async def _stage_verify(self) -> None:
        verifiers = self._by_role(_VERIFIER_ROLE)
        if not verifiers:
            return
        self.deps.set_stage("verifying")
        upstream = self._collect_reports((_CRITIC_ROLE, _REVIEWER_ROLE))
        cand = self._candidate_summaries()
        for node in verifiers:
            if self.deps.cancelled():
                return
            inv = self._invocation(
                node, stage="verifying", candidates=cand, upstream=upstream
            )
            await self._run_json_node(node, inv)

    def _collect_reports(self, roles: tuple[str, ...]) -> list[dict[str, Any]]:
        out = []
        for n in self.nodes:
            if n.role in roles:
                oc = self.outcomes.get(n.node_id)
                if oc and oc.artifact is not None:
                    out.append({
                        "artifact_id": n.node_id, "artifact_type": n.artifact_type,
                        "role": n.role, "payload": oc.artifact.payload,
                    })
        return out

    # -- blind anonymisation ------------------------------------------------

    def _anonymize(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Return (shuffled anonymized candidates, label->node_id map)."""
        done = [
            n for n in self._candidate_nodes
            if (oc := self.outcomes.get(n.node_id)) and oc.status == "done"
            and oc.user_text.strip()
        ]
        self.rng.shuffle(done)
        anon: list[dict[str, Any]] = []
        label_map: dict[str, str] = {}
        for i, n in enumerate(done, start=1):
            label = f"C{i}"
            label_map[label] = n.node_id
            anon.append({
                "candidate_id": label,
                "answer": self.outcomes[n.node_id].user_text,
            })
        return anon, label_map

    # -- judging ------------------------------------------------------------

    async def _stage_judge(
        self, anon: list[dict[str, Any]], label_map: dict[str, str]
    ) -> tuple[list[str], list[str]]:
        """Run the blind judge panel. Returns (ranked_node_ids, guidance)."""
        judges = self._by_role(_JUDGE_ROLE)
        labels = [c["candidate_id"] for c in anon]
        if not judges or len(labels) <= 1:
            ranked = [label_map[l] for l in labels]
            return ranked, []
        self.deps.set_stage("judging")
        borda: dict[str, float] = {l: 0.0 for l in labels}
        guidance: list[str] = []
        any_ranked = False
        for node in judges:
            if self.deps.cancelled():
                break
            inv = self._invocation(
                node, stage="judging", candidates=anon, rubric=self.rubric
            )
            oc = await self._run_json_node(node, inv)
            if oc.status != "done" or oc.artifact is None:
                continue
            payload = oc.artifact.payload or {}
            ranking = _string_list(payload.get("ranking"))
            ranking = [l for l in ranking if l in borda]
            if ranking:
                any_ranked = True
                k = len(ranking)
                for pos, label in enumerate(ranking):
                    borda[label] += (k - pos)
            g = payload.get("synthesis_guidance")
            if isinstance(g, str) and g.strip():
                guidance.append(g.strip())
            elif isinstance(g, dict):
                guidance.append(_stringify(g))
            self.deps.emit(
                "judge.completed",
                {"task_id": node.node_id, "ranking": ranking,
                 "scores": payload.get("scores", [])},
            )
        if not any_ranked:
            ranked = [label_map[l] for l in labels]
            return ranked, guidance
        ordered = sorted(labels, key=lambda l: (-borda[l], l))
        ranked = [label_map[l] for l in ordered]
        return ranked, guidance

    # -- synthesis (streamed markdown) -------------------------------------

    def _synth_messages(
        self,
        node: PlanNode,
        anon: list[dict[str, Any]],
        guidance: Sequence[str],
        critic_findings: Sequence[str],
        repair_instr: str | None = None,
        round_: int = 1,
    ) -> list[dict[str, str]]:
        """Blueprint composition for the blind synthesizer.

        Same Part-0 order as every other role (GLOBAL_PROTOCOL_v1 + role prompt
        + AGENT_INVOCATION_JSON). The anonymized candidates, judge guidance and
        high-severity critic findings all travel inside the invocation's typed
        inputs, so no role/model identity ever leaks. The final answer SURFACE
        stays Markdown (doc-1 hybrid): Markdown directive + must_return_json
        set to False.
        """
        role_body = self.deps.prompt_for(node.role, 0)
        upstream: list[dict[str, Any]] = []
        if guidance:
            upstream.append(
                {"artifact_type": "judge_synthesis_guidance", "items": list(guidance)}
            )
        if critic_findings:
            upstream.append(
                {"artifact_type": "high_severity_critic_findings",
                 "items": list(critic_findings)}
            )
        if repair_instr:
            upstream.append(
                {"artifact_type": "audit_repair_request", "instructions": repair_instr}
            )
        inv = self._invocation(
            node, stage="synthesizing", round_=round_,
            candidates=anon, upstream=upstream, rubric=self.rubric,
        )
        inv.output_contract.must_return_json = False
        messages = compose_with_invocation(role_body, inv)
        messages[0]["content"] += "\n\n" + _SYNTH_MARKDOWN_DIRECTIVE
        return messages

    async def _run_synth(
        self,
        node: PlanNode,
        anon: list[dict[str, Any]],
        guidance: Sequence[str],
        critic_findings: Sequence[str],
        repair_instr: str | None = None,
        round_: int = 1,
    ) -> str:
        self._emit_started(node)
        messages = self._synth_messages(
            node, anon, guidance, critic_findings, repair_instr, round_=round_
        )
        used_models: set[str] = {node.model} if node.model else set()
        active_node = node
        attempts = 0
        full = ""
        error: str | None = None

        for pass_idx in range(2):
            try:
                attempts += 1
                full = await self.deps.runner.complete(active_node, messages, stream=True)
                full = (full or "").strip()
                if full:
                    error = None
                    break
                error = "empty synthesis"
            except Exception as exc:  # noqa: BLE001
                full = ""
                error = f"runner error: {exc}"

            if pass_idx == 0:
                switched = self._switch_model_for_retry(
                    active_node, used_models, error or "synthesizer failed", attempts
                )
                if switched is not None:
                    active_node = switched
                    continue
            break

        art = BaseArtifact(
            artifact_id=_new_id(), run_id=self.run_id, node_id=node.node_id,
            role_id=node.role, artifact_type=node.artifact_type,
            status=ArtifactStatus.ok if full else ArtifactStatus.failed,
            created_at=_now_iso(),
            summary="final synthesized answer" if full else (error or "empty synthesis"),
            payload={"user_visible_answer": full, "answer_format": "markdown",
                     "round": round_},
        )
        status = "done" if full else "failed"
        self.deps.on_node_status(node.node_id, status)
        self.deps.on_artifact(active_node, art, full)
        if full:
            self._emit_completed(active_node, len(full))
        else:
            self._emit_failed(active_node, error or "empty synthesis")
        self.outcomes[node.node_id] = NodeOutcome(
            node=active_node, status=status, raw_text=full, artifact=art,
            user_text=full, error=error,
        )
        return full

    # -- auditing -----------------------------------------------------------

    async def _stage_audit(self, final_answer: str) -> tuple[str, str | None]:
        """Run the auditor. Returns (verdict, repair_instructions|None)."""
        auditors = self._by_role(_AUDITOR_ROLE)
        if not auditors or not final_answer.strip():
            return "pass", None
        self.deps.set_stage("auditing")
        node = auditors[0]
        inv = self._invocation(
            node, stage="auditing",
            upstream=[{"artifact_id": "final", "artifact_type": "final_answer",
                       "user_visible_answer": final_answer}],
        )
        oc = await self._run_json_node(node, inv)
        if oc.status != "done" or oc.artifact is None:
            return "pass", None
        payload = oc.artifact.payload or {}
        verdict = str(payload.get("verdict") or "pass").lower()
        repair = payload.get("repair_request")
        instr: str | None = None
        if isinstance(repair, dict) and repair.get("needed"):
            instr = _stringify(
                repair.get("instructions") or repair.get("issue") or repair
            )
        return verdict, instr

    # -- top-level driver ---------------------------------------------------

    async def run(self) -> PipelineResult:
        if self.deps.cancelled():
            return PipelineResult(final_answer="", status="cancelled")

        await self._stage_plan()
        if self.deps.cancelled():
            return self._result("", "cancelled", [])

        await self._stage_solving()
        if self.deps.cancelled():
            return self._result("", "cancelled", [])

        good = [
            n for n in self._candidate_nodes
            if (oc := self.outcomes.get(n.node_id)) and oc.status == "done"
            and oc.user_text.strip()
        ]
        if not good:
            return self._result("", "failed", [])

        await self._stage_critique()
        await self._stage_verify()

        anon, label_map = self._anonymize()
        ranked, guidance = await self._stage_judge(anon, label_map)
        critic_findings = self._high_severity_findings()

        synth_nodes = self._by_role(_SYNTH_ROLE)
        if not synth_nodes:
            # No synthesizer planned: fall back to the top-ranked candidate.
            best = ranked[0] if ranked else good[0].node_id
            answer = self.outcomes[best].user_text
            return self._result(answer, "completed", ranked)

        synth = synth_nodes[0]
        self.deps.set_stage("synthesizing")
        answer = await self._run_synth(synth, anon, guidance, critic_findings, round_=1)
        rounds = 1

        if not answer:
            # Synthesis failed: degrade to the best candidate answer.
            best = ranked[0] if ranked else good[0].node_id
            return self._result(self.outcomes[best].user_text, "partial", ranked)

        # Audit + at most one targeted repair round.
        verdict, repair = await self._stage_audit(answer)
        if (
            verdict == "repair_required"
            and repair
            and self.deps.max_repair_rounds >= 1
            and not self.deps.cancelled()
        ):
            self.deps.set_stage("repairing")
            rounds = 2
            repaired = await self._run_synth(
                synth, anon, guidance, critic_findings, repair_instr=repair, round_=2
            )
            if repaired:
                answer = repaired
                self.deps.set_stage("auditing")
                verdict, _ = await self._stage_audit(answer)

        status = "completed" if verdict != "fail" else "partial"
        return self._result(answer, status, ranked, rounds=rounds)

    # -- helpers ------------------------------------------------------------

    def _high_severity_findings(self) -> list[str]:
        out: list[str] = []
        for n in self.nodes:
            if n.role not in (_CRITIC_ROLE, _REVIEWER_ROLE):
                continue
            oc = self.outcomes.get(n.node_id)
            if not oc or oc.artifact is None:
                continue
            findings = (oc.artifact.payload or {}).get("findings")
            if not isinstance(findings, list):
                continue
            for f in findings:
                if not isinstance(f, dict):
                    continue
                sev = str(f.get("severity", "")).lower()
                if sev in ("high", "critical"):
                    out.append(_stringify(
                        f.get("issue") or f.get("description") or f.get("message") or f
                    ))
        return out[:8]

    def _result(
        self, answer: str, status: str, ranking: list[str], *, rounds: int = 1
    ) -> PipelineResult:
        return PipelineResult(
            final_answer=answer, status=status, outcomes=self.outcomes,
            ranking=ranking, rounds=rounds,
        )


# --------------------------------------------------------------------------- #
# Small pure helpers (module-level so they are unit-testable in isolation).
# --------------------------------------------------------------------------- #


def _user_text(artifact: BaseArtifact, raw: str) -> str:
    """Extract the user-visible text from a candidate artifact."""
    payload = artifact.payload or {}
    for key in ("user_visible_answer", "answer", "direct_answer", "content"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    if artifact.summary and artifact.summary.strip():
        return artifact.summary.strip()
    return (raw or "").strip()


def _plan_criteria(value: Any) -> list[str]:
    """Flatten a plan's acceptance_criteria (list of dicts/strings) to strings."""
    out: list[str] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                txt = (
                    item.get("criterion") or item.get("text")
                    or item.get("description") or item.get("must") or ""
                )
                s = _stringify(txt)
                if s.strip():
                    out.append(s)
    return out[:12]


def _plan_str_list(value: Any) -> list[str]:
    """Flatten a plan's constraints (list of dicts/strings) to strings."""
    out: list[str] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, str) and item.strip():
                out.append(item.strip())
            elif isinstance(item, dict):
                s = _stringify(
                    item.get("constraint") or item.get("text")
                    or item.get("description") or ""
                )
                if s.strip():
                    out.append(s)
    return out[:12]


def _plan_rubric(value: Any) -> dict[str, float] | None:
    """Adopt a planner rubric only when its weights form a sane distribution.

    Accepts (in priority order):
    - Spec §5.2 shape: ``{"dimensions": [{"dimension_id"|"name", "weight": n}, ...]}
    - Nested ``{"weights": {dimension: weight}}``
    - Flat ``{dimension: weight}`` map

    Non-numeric/negative weights or an empty map are rejected (return None ->
    keep the pipeline default). Weights that do not sum to ~1.0 are normalized.
    """
    if not isinstance(value, dict) or not value:
        return None

    weights: dict[str, float] = {}

    # Spec shape: rubric.dimensions[{dimension_id|name, weight}]
    dims = value.get("dimensions")
    if isinstance(dims, list) and dims:
        for item in dims:
            if not isinstance(item, dict):
                continue
            key = (
                item.get("dimension_id") or item.get("name")
                or item.get("id") or item.get("key")
            )
            if not isinstance(key, str) or not key.strip():
                continue
            try:
                f = float(item.get("weight", 0))
            except (TypeError, ValueError):
                continue
            if f < 0:
                continue
            weights[key.strip()] = f
    else:
        raw = value.get("weights") if isinstance(value.get("weights"), dict) else value
        if not isinstance(raw, dict) or not raw:
            return None
        for k, v in raw.items():
            if not isinstance(k, str):
                return None
            # Skip non-weight bookkeeping keys if a full rubric object slipped in.
            if k in ("dimensions", "veto_conditions", "version", "rubric_version"):
                continue
            try:
                f = float(v)
            except (TypeError, ValueError):
                return None
            if f < 0:
                return None
            weights[k] = f

    if not weights:
        return None
    total = sum(weights.values())
    if total <= 0:
        return None
    if abs(total - 1.0) > 0.05:
        weights = {k: v / total for k, v in weights.items()}
    return weights


def _string_list(value: Any) -> list[str]:
    """Coerce a ranking-ish value into a list of candidate-id strings."""
    if isinstance(value, list):
        out = []
        for v in value:
            if isinstance(v, str):
                out.append(v)
            elif isinstance(v, dict):
                cid = v.get("candidate_id") or v.get("id")
                if isinstance(cid, str):
                    out.append(cid)
        return out
    return []


def _stringify(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    try:
        import json
        return json.dumps(value, ensure_ascii=False)[:600]
    except Exception:  # noqa: BLE001
        return str(value)[:600]
