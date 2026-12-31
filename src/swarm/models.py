"""Shared shapes: the trip brief every agent receives, and what the supervisor records about a run."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Brief(BaseModel):
    """The user's request in structured form. Agents each take what they need and ask for what is missing."""

    origin: str | None = None
    destination: str | None = None
    depart_date: str | None = None
    month: str | None = None
    nights: int = Field(default=3, ge=1, le=60)
    budget: float | None = None
    currency: str = "USD"
    interests: list[str] = []
    travelers: int = Field(default=1, ge=1, le=20)


AgentState = Literal[
    "pending", "working", "completed", "input-required", "failed", "skipped", "unavailable"
]


class AgentResult(BaseModel):
    agent: str
    state: AgentState = "pending"
    task_id: str | None = None
    context_id: str | None = None
    request: str = ""
    text: str = ""
    data: dict[str, Any] = {}
    error: str | None = None
    started_at: float | None = None
    duration_s: float | None = None
    attempts: int = 0
    tool_calls: list[dict[str, Any]] = []


class RunResult(BaseModel):
    answer: str = ""
    brief: Brief = Brief()
    selected: list[str] = []
    results: dict[str, AgentResult] = {}
    degraded: bool = False
    pending_question: dict[str, str] | None = (
        None  # {"agent": ..., "question": ...} when an agent needs input
    )
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
