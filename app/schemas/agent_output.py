"""Structured agent output contract (the pipeline's OUTPUT SCHEMA).

An agent returns a plain-Markdown answer, optionally followed by a machine
readable META block (see app/prompts/protocol.STRUCTURED_OUTPUT_CONTRACT). The
parser in app/prompts/envelope.py turns that into this envelope: the clean
answer plus optional structured metadata that is written to the artifact
blackboard (claims / confidence / assumptions / open questions).

Keeping this as a real schema (not ad-hoc dicts) means every stage -- candidate,
critic, judge, synthesizer, auditor -- reads and writes the same shape.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AgentEnvelope(BaseModel):
    answer: str = ""
    claims: list[str] = Field(default_factory=list)
    confidence: float | None = None
    assumptions: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
