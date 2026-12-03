"""The 16-role registry for the Council pipeline.

Each RoleSpec maps a pipeline role to:
- the RunStatus stage it belongs to, and
- the `selection_role` key used by app.models.selection.select_model, which is
  matched against each model's `preferred_roles` in app/models/metadata.py.

Keeping role ids and selection keys aligned with metadata means the planner can
name a role and the registry can hand it the right model without extra mapping.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.enums import RunStatus


@dataclass(frozen=True)
class RoleSpec:
    id: str
    name_zh: str
    stage: RunStatus
    selection_role: str
    default_instances: int = 1
    is_candidate: bool = False  # participates in the parallel solving pool
    description: str = ""


# Insertion order roughly follows the pipeline stage order.
ROLES: dict[str, RoleSpec] = {
    "router": RoleSpec(
        "router", "Router 路由器", RunStatus.routing, "router",
        description="判定任务复杂度与模式，决定参与角色与并行度。",
    ),
    "planner": RoleSpec(
        "planner", "Planner 规划器", RunStatus.planning, "planner",
        description="把问题拆解为可并行的子任务与验收标准。",
    ),
    "chief_reasoner": RoleSpec(
        "chief_reasoner", "首席综合推理", RunStatus.solving, "chief_reasoner",
        is_candidate=True,
        description="最强推理，产出高质量候选答案。",
    ),
    "expert_a": RoleSpec(
        "expert_a", "通用专家 A", RunStatus.solving, "expert_a",
        is_candidate=True, description="独立候选答案。",
    ),
    "expert_b": RoleSpec(
        "expert_b", "通用专家 B", RunStatus.solving, "expert_b",
        is_candidate=True,
        description="独立候选答案（尽量换模型家族，避免同源盲区）。",
    ),
    "expert_c": RoleSpec(
        "expert_c", "通用专家 C", RunStatus.solving, "expert_c",
        is_candidate=True, description="独立候选答案。",
    ),
    "longform_zh": RoleSpec(
        "longform_zh", "中文长文专家", RunStatus.solving, "longform_zh",
        is_candidate=True, description="中文长文 / 结构化写作候选。",
    ),
    "first_principles": RoleSpec(
        "first_principles", "第一性原理 / 反方", RunStatus.solving, "first_principles",
        is_candidate=True, description="第一性原理拆解，并提出反方视角。",
    ),
    "lead_coder": RoleSpec(
        "lead_coder", "首席 Coder", RunStatus.solving, "lead_coder",
        is_candidate=True, description="核心 / 跨文件编码候选，啃硬骨头。",
    ),
    "module_coder": RoleSpec(
        "module_coder", "模块 Coder", RunStatus.solving, "module_coder",
        is_candidate=True, description="单模块编码候选，适合并行铺量。",
    ),
    "code_reviewer": RoleSpec(
        # Stage matches the pipeline: code_reviewer runs in the critiquing pass
        # alongside Critic (orchestrator builds it with stage="critiquing").
        "code_reviewer", "代码 Reviewer", RunStatus.critiquing, "code_reviewer",
        description="审查候选代码，指出缺陷并给出修改意见。",
    ),
    "critic": RoleSpec(
        "critic", "Critic 批判者", RunStatus.critiquing, "critic",
        description="批判候选答案，找出漏洞、风险与未覆盖点。",
    ),
    "judge": RoleSpec(
        "judge", "Judge Panel 盲评", RunStatus.judging, "judge",
        default_instances=2,
        description="盲评候选答案并打分（双评委降低单评委偏差）。",
    ),
    "synthesizer": RoleSpec(
        "synthesizer", "Synthesizer 综合者", RunStatus.synthesizing, "synthesizer",
        description="融合优胜候选与批判意见，产出终稿。",
    ),
    "auditor": RoleSpec(
        "auditor", "Final Auditor 终审", RunStatus.auditing, "auditor",
        description="终审事实一致性与验收标准，最后把关。",
    ),
    "verifier": RoleSpec(
        "verifier", "Verifier 验证 / 集成", RunStatus.verifying, "verifier",
        description="跑测试 / 集成，客观判定是否收敛。",
    ),
}


def get_role(role_id: str) -> RoleSpec:
    try:
        return ROLES[role_id]
    except KeyError as exc:
        raise KeyError(f"unknown role id: {role_id!r}") from exc


def candidate_role_ids() -> list[str]:
    """Role ids that generate candidate answers in the parallel solving pool."""
    return [rid for rid, spec in ROLES.items() if spec.is_candidate]
