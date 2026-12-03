"""End-to-end tests for the L5 blueprint pipeline engine (Milestone 2).

The engine (app/orchestration/pipeline.py) is pure orchestration: all I/O is
injected via PipelineDeps, so the whole council workflow runs here against a
scripted FakeRunner with no network / config / upstream. This is how we verify
the pipeline without the local restricted text-only LLM gateway.

Covered:
- full balanced flow (experts -> critic -> judge -> synth -> audit)
- blind review (judges + synthesizer only ever see anonymized C1..Cn, never
  role or model identity)
- judge panel aggregation into a candidate ranking
- the single audit repair round (repair_required -> re-synthesize -> re-audit)
- expert-all-fail and no-synthesizer fallbacks
- cancellation
- council shape (two judges + verifier)
- pure helpers (_user_text / _string_list / _stringify)
"""

from __future__ import annotations

import asyncio
import json

from app.orchestration.pipeline import (
    Pipeline,
    PipelineDeps,
    PlanNode,
    _string_list,
    _stringify,
    _user_text,
)
from app.schemas.artifacts import ArtifactStatus, BaseArtifact

import random

_NEUTRAL = {
    "chief_reasoner": "Alpha body content",
    "expert_a": "Beta body content",
    "expert_b": "Gamma body content",
    "lead_coder": "Delta body content",
}


class FakeRunner:
    """Scripted runner returning role-appropriate JSON (or streamed markdown)."""

    def __init__(
        self,
        *,
        audit_verdicts=("pass",),
        judge_ranking=("C1", "C2", "C3"),
        fail_roles=(),
        synth_text="FINAL MARKDOWN ANSWER",
        synth_empty=False,
        candidate_plain=False,
    ) -> None:
        self.calls: list[tuple[str, str, bool]] = []
        self.synth_messages: list[list[dict]] = []
        self.judge_messages: list[list[dict]] = []
        self._audit_verdicts = list(audit_verdicts)
        self._audit_i = 0
        self._ranking = list(judge_ranking)
        self._fail = set(fail_roles)
        self._plain = candidate_plain
        self._synth_text = "" if synth_empty else synth_text

    async def complete(self, node, messages, *, stream: bool = False) -> str:
        self.calls.append((node.node_id, node.role, stream))
        role = node.role
        if role in self._fail:
            # A hard upstream error (network/refusal) surfaces as node failure.
            raise RuntimeError("simulated upstream failure")
        if stream:
            self.synth_messages.append(messages)
            return self._synth_text
        if role == "judge":
            self.judge_messages.append(messages)
            payload = {
                "ranking": self._ranking,
                "scores": [{"candidate_id": c, "weighted_total": 8.0} for c in self._ranking],
                "synthesis_guidance": "prefer the clearest correct answer",
            }
            return json.dumps({"artifact_type": "judge_report", "summary": "j", "payload": payload})
        if role == "auditor":
            verdict = self._audit_verdicts[min(self._audit_i, len(self._audit_verdicts) - 1)]
            self._audit_i += 1
            payload = {"verdict": verdict}
            if verdict == "repair_required":
                payload["repair_request"] = {"needed": True, "instructions": "fix issue X precisely"}
            return json.dumps({"artifact_type": "audit_report", "summary": "a", "payload": payload})
        if role == "critic":
            payload = {"findings": [{"severity": "high", "issue": "missing edge case"}]}
            return json.dumps({"artifact_type": "critic_report", "summary": "c", "payload": payload})
        if role == "code_reviewer":
            return json.dumps({"artifact_type": "critic_report", "summary": "r", "payload": {"findings": []}})
        if role == "verifier":
            return json.dumps({"artifact_type": "verification_report", "summary": "v", "payload": {"passed": True}})
        # expert candidate (answer chain): may answer in plain Markdown or,
        # out of habit, wrap the answer in a JSON artifact.
        answer = _NEUTRAL.get(role, f"body for {node.node_id}")
        if self._plain:
            return answer
        return json.dumps({"artifact_type": node.artifact_type, "summary": "e", "payload": {"answer": answer}})


def make_deps(runner, *, cancelled=False):
    log = {"events": [], "artifacts": [], "nodes": [], "statuses": [], "stages": []}

    def emit(t, d=None):
        log["events"].append((t, d or {}))

    def set_stage(s):
        log["stages"].append(s)
        log["events"].append(("run.stage_changed", {"stage": s}))

    def on_node_create(n):
        log["nodes"].append(n.node_id)

    def on_node_status(nid, s):
        log["statuses"].append((nid, s))

    def on_artifact(n, a, c):
        log["artifacts"].append((n.node_id, n.role, a.artifact_type, c))

    deps = PipelineDeps(
        runner=runner, emit=emit, set_stage=set_stage,
        on_node_create=on_node_create, on_node_status=on_node_status,
        on_artifact=on_artifact, prompt_for=lambda role, ji: f"PROMPT[{role}:{ji}]",
        cancelled=lambda: cancelled, concurrency=4, max_repair_rounds=1,
    )
    return deps, log


def balanced_nodes():
    cands = (
        PlanNode("cand-1", "chief_reasoner", "expert_candidate", "model-x", "CR", "solving"),
        PlanNode("cand-2", "expert_a", "expert_candidate", "model-y", "EA", "solving"),
        PlanNode("cand-3", "expert_b", "expert_candidate", "model-z", "EB", "solving"),
    )
    dep = tuple(c.node_id for c in cands)
    return [
        *cands,
        PlanNode("critic", "critic", "critic_report", "model-c", "Critic", "critiquing", dep),
        PlanNode("judge-1", "judge", "judge_report", "model-j", "Judge", "judging", dep, 0),
        PlanNode("synth", "synthesizer", "final_answer", "model-s", "Synth", "synthesizing", dep),
        PlanNode("audit", "auditor", "audit_report", "model-a", "Audit", "auditing", ("synth",)),
    ]


def council_nodes():
    cands = (
        PlanNode("cand-1", "chief_reasoner", "expert_candidate", "model-x", "CR", "solving"),
        PlanNode("cand-2", "expert_a", "expert_candidate", "model-y", "EA", "solving"),
        PlanNode("cand-3", "expert_b", "expert_candidate", "model-z", "EB", "solving"),
    )
    dep = tuple(c.node_id for c in cands)
    return [
        *cands,
        PlanNode("critic", "critic", "critic_report", "model-c", "Critic", "critiquing", dep),
        PlanNode("verify", "verifier", "verification_report", "model-v", "Verify", "verifying", dep),
        PlanNode("judge-1", "judge", "judge_report", "model-j", "Judge1", "judging", dep, 0),
        PlanNode("judge-2", "judge", "judge_report", "model-k", "Judge2", "judging", dep, 1),
        PlanNode("synth", "synthesizer", "final_answer", "model-s", "Synth", "synthesizing", dep),
        PlanNode("audit", "auditor", "audit_report", "model-a", "Audit", "auditing", ("synth",)),
    ]


def run_pipe(nodes, runner, deps, *, mode="balanced", is_coding=False, seed=0):
    pipe = Pipeline(
        run_id="run1", query="How should I design X?", mode=mode,
        is_coding=is_coding, nodes=nodes, deps=deps, rng=random.Random(seed),
    )
    return asyncio.run(pipe.run())


# --------------------------------------------------------------------------- #
# Full flow
# --------------------------------------------------------------------------- #


def test_full_balanced_flow_completes():
    runner = FakeRunner()
    deps, log = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)

    assert result.status == "completed"
    assert result.final_answer == "FINAL MARKDOWN ANSWER"
    assert result.rounds == 1
    roles_called = {r for _, r, _ in runner.calls}
    assert {"chief_reasoner", "expert_a", "expert_b", "critic", "judge", "synthesizer", "auditor"} <= roles_called
    # synthesizer ran as a stream.
    assert ("synth", "synthesizer", True) in runner.calls


def test_stage_sequence_and_events():
    runner = FakeRunner()
    deps, log = make_deps(runner)
    run_pipe(balanced_nodes(), runner, deps)

    assert log["stages"][:5] == [
        "solving", "critiquing", "judging", "synthesizing", "auditing",
    ]
    types = {t for t, _ in log["events"]}
    # artifact.created is emitted by the on_artifact dep (the orchestrator), not
    # the engine; the engine persists via on_artifact (checked below).
    assert {"agent.started", "agent.completed", "judge.completed"} <= types
    # A final_answer artifact was persisted.
    assert any(a[2] == "final_answer" for a in log["artifacts"])
    assert any(a[2] == "expert_candidate" for a in log["artifacts"])


def test_blind_review_hides_identity_from_judge_and_synth():
    runner = FakeRunner()
    deps, _ = make_deps(runner)
    run_pipe(balanced_nodes(), runner, deps)

    # Judge input: anonymized candidate_id labels, no role/model identity.
    judge_user = runner.judge_messages[0][1]["content"]
    assert "candidate_id" in judge_user
    for leak in ("chief_reasoner", "expert_a", "expert_b", "model-x", "model-y", "model-z"):
        assert leak not in judge_user

    # Synthesizer input: labelled candidate blocks, no role/model identity.
    synth_user = runner.synth_messages[0][1]["content"]
    assert "candidate_id" in synth_user
    for leak in ("chief_reasoner", "expert_a", "model-x", "model-y", "model-z"):
        assert leak not in synth_user
    # But the actual (neutral) candidate content is present.
    assert "Alpha body content" in synth_user


def test_judge_produces_full_candidate_ranking():
    runner = FakeRunner(judge_ranking=("C2", "C1", "C3"))
    deps, _ = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert sorted(result.ranking) == ["cand-1", "cand-2", "cand-3"]
    assert len(result.ranking) == 3


# --------------------------------------------------------------------------- #
# Repair loop
# --------------------------------------------------------------------------- #


def test_audit_repair_round_resynthesizes_once():
    runner = FakeRunner(audit_verdicts=("repair_required", "pass"))
    deps, log = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)

    assert result.status == "completed"
    assert result.rounds == 2
    synth_calls = [c for c in runner.calls if c[1] == "synthesizer"]
    assert len(synth_calls) == 2
    audit_calls = [c for c in runner.calls if c[1] == "auditor"]
    assert len(audit_calls) == 2
    # The repair instruction reached the second synthesis.
    assert "fix issue X precisely" in runner.synth_messages[1][1]["content"]
    assert "repairing" in log["stages"]


def test_repair_capped_at_one_round():
    # Auditor always asks for repair; max_repair_rounds=1 must stop at round 2.
    runner = FakeRunner(audit_verdicts=("repair_required",))
    deps, _ = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    synth_calls = [c for c in runner.calls if c[1] == "synthesizer"]
    assert len(synth_calls) == 2  # original + exactly one repair
    assert result.rounds == 2


# --------------------------------------------------------------------------- #
# Failure / fallback / cancellation
# --------------------------------------------------------------------------- #


def test_candidate_plain_markdown_succeeds():
    # The core fix: an expert answering in plain Markdown (no JSON) must NOT
    # be treated as a failure, and its text must reach the synthesizer.
    runner = FakeRunner(candidate_plain=True)
    deps, log = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert result.status == "completed"
    synth_user = runner.synth_messages[0][1]["content"]
    assert "Alpha body content" in synth_user
    # every candidate produced a non-failed artifact carrying markdown
    cand_arts = [a for a in log["artifacts"] if a[2] == "expert_candidate"]
    assert len(cand_arts) == 3
    assert all(c[3].strip() for c in cand_arts)


def test_candidate_json_wrapper_is_unwrapped_to_answer():
    # If a model wraps its answer in JSON, we salvage payload.answer so the
    # user never sees raw JSON downstream.
    runner = FakeRunner()  # candidates return JSON wrappers
    deps, _ = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert result.status == "completed"
    synth_user = runner.synth_messages[0][1]["content"]
    assert "Alpha body content" in synth_user
    # The raw candidate JSON wrapper (its own summary/payload envelope) never
    # leaks through; only the unwrapped answer travels in candidate_artifacts.
    assert '"summary": "e"' not in synth_user
    assert '"payload"' not in synth_user


def test_all_experts_fail_yields_failed():
    runner = FakeRunner(fail_roles=("chief_reasoner", "expert_a", "expert_b"))
    deps, _ = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert result.status == "failed"
    assert result.final_answer == ""
    # Never reached synthesis.
    assert not any(c[1] == "synthesizer" for c in runner.calls)


def test_empty_synth_degrades_to_partial_with_candidate():
    runner = FakeRunner(synth_empty=True)
    deps, _ = make_deps(runner)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert result.status == "partial"
    assert result.final_answer in _NEUTRAL.values()


def test_no_synth_node_falls_back_to_top_candidate():
    nodes = [n for n in balanced_nodes() if n.role != "synthesizer"]
    runner = FakeRunner()
    deps, _ = make_deps(runner)
    result = run_pipe(nodes, runner, deps)
    assert result.status == "completed"
    assert result.final_answer in _NEUTRAL.values()


def test_cancelled_before_start():
    runner = FakeRunner()
    deps, _ = make_deps(runner, cancelled=True)
    result = run_pipe(balanced_nodes(), runner, deps)
    assert result.status == "cancelled"
    assert runner.calls == []


# --------------------------------------------------------------------------- #
# Council shape
# --------------------------------------------------------------------------- #


def test_council_runs_two_judges_and_verifier():
    runner = FakeRunner()
    deps, log = make_deps(runner)
    result = run_pipe(council_nodes(), runner, deps, mode="expert_council")
    assert result.status == "completed"
    judge_calls = [c for c in runner.calls if c[1] == "judge"]
    assert len(judge_calls) == 2
    assert any(c[1] == "verifier" for c in runner.calls)
    assert "verifying" in log["stages"]
    # Two blind judge reports emitted.
    assert sum(1 for t, _ in log["events"] if t == "judge.completed") == 2


# --------------------------------------------------------------------------- #
# Pure helpers
# --------------------------------------------------------------------------- #


def _art(payload, *, summary="", status=ArtifactStatus.ok):
    return BaseArtifact(
        artifact_id="a", run_id="r", node_id="n", role_id="expert_a",
        artifact_type="expert_candidate", status=status, summary=summary,
        created_at="2026-07-16T00:00:00+00:00", payload=payload,
    )


def test_user_text_prefers_answer_then_summary_then_raw():
    assert _user_text(_art({"answer": "the answer"}), "RAW") == "the answer"
    assert _user_text(_art({"user_visible_answer": "uva"}), "RAW") == "uva"
    assert _user_text(_art({}, summary="just a summary"), "RAW") == "just a summary"
    assert _user_text(_art({}), "RAW ONLY") == "RAW ONLY"


def test_string_list_coerces_mixed_ranking():
    assert _string_list(["C1", "C2"]) == ["C1", "C2"]
    assert _string_list([{"candidate_id": "C3"}, {"id": "C4"}, 5]) == ["C3", "C4"]
    assert _string_list("nope") == []
    assert _string_list(None) == []


def test_stringify_handles_str_and_dict():
    assert _stringify("  hi  ") == "hi"
    out = _stringify({"a": 1})
    assert '"a"' in out and "1" in out
