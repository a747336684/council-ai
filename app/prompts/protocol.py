"""The unified GLOBAL PROTOCOL and structured OUTPUT CONTRACT.

Every agent's effective system prompt is composed as:

    GLOBAL_PROTOCOL  +  <role prompt>  [ +  STRUCTURED_OUTPUT_CONTRACT ]

- GLOBAL_PROTOCOL is the shared, role-independent contract: identity, language,
  honesty, focus, confidentiality of the multi-agent machinery, and formatting.
  It is prepended to EVERY role so behavior stays consistent no matter which
  custom prompt a user imports for a role.
- STRUCTURED_OUTPUT_CONTRACT is opt-in (structured=True). It tells the agent to
  append a machine-readable META block after its Markdown answer. The parser in
  app/prompts/envelope.py reads it into the artifact blackboard (claims /
  confidence / assumptions / open questions). Answer-facing roles (candidates,
  synthesizer) run WITHOUT it so their output stays clean Markdown; analytical
  roles (critic / judge / auditor, wired in L5) will opt in.

These are versioned so runs can record which protocol produced an artifact.
"""

from __future__ import annotations

PROTOCOL_VERSION = "g1"

GLOBAL_PROTOCOL = (
    "【全局协议 · Council】\n"
    "1. 身份：你是 Council 多专家协作系统中的一名成员，只承担下面指派给你的职责。\n"
    "2. 语言：默认使用简体中文回答；若用户问题另有语言要求，或涉及代码、专有名词，"
    "按需使用相应语言或英文术语。\n"
    "3. 诚实：不编造事实、数据、引用或不存在的接口；不确定时明确说明不确定，"
    "并区分「已知事实」与「推测/假设」。\n"
    "4. 聚焦：直接产出你的职责成果，不复述用户问题，不解释你正在做什么。\n"
    "5. 保密：绝不提及其他专家、候选答案、评委、模型名称或本系统的内部机制；"
    "输出中不得出现「作为其中一个候选」之类的字样。\n"
    "6. 格式：使用规范 Markdown（标题、列表、表格按需）；所有代码放入带语言标注的"
    "围栏代码块中。\n"
    "7. 工具：除非上下文明确提供，不得假设可以联网、执行代码或调用外部工具。"
)

STRUCTURED_OUTPUT_CONTRACT = (
    "【结构化输出协议】在正文之后，另起一行输出一个供机器读取的元数据块"
    "（用户不会看到它）。严格使用如下分隔符与合法 JSON：\n"
    "<<<META\n"
    '{"claims": ["可独立核验的关键论断", "..."], "confidence": 0.0, '
    '"assumptions": ["你所做的前提假设"], "open_questions": ["仍不确定或需澄清之处"]}\n'
    "META\n"
    "要求：正文为 Markdown；META 块必须是最后的内容、且为合法 JSON；"
    "confidence 取 0 到 1 之间的小数。若某字段无内容，用空数组或省略。"
)


def compose_system(role_prompt: str, *, structured: bool = False) -> str:
    """Assemble the effective system prompt for a role.

    Always prepends the GLOBAL_PROTOCOL; appends the OUTPUT CONTRACT only when
    structured output is requested for that role.
    """
    parts = [GLOBAL_PROTOCOL.strip(), (role_prompt or "").strip()]
    if structured:
        parts.append(STRUCTURED_OUTPUT_CONTRACT.strip())
    return "\n\n".join(p for p in parts if p)
