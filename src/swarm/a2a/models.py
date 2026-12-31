"""A subset of the A2A (Agent2Agent) protocol, JSON-RPC binding: agent card, messages, tasks, events."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

PROTOCOL_VERSION = "0.3.0"
TaskState = Literal[
    "submitted", "working", "input-required", "completed", "canceled", "failed", "rejected"
]
FINAL_STATES: set[str] = {"completed", "canceled", "failed", "rejected"}

# JSON-RPC and A2A error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = (
    -32700,
    -32600,
    -32601,
    -32602,
    -32603,
)
TASK_NOT_FOUND, TASK_NOT_CANCELABLE = -32001, -32002


def now() -> str:
    return datetime.now(UTC).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex


class Wire(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)

    def dump(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True, exclude_none=True)


class Part(Wire):
    kind: Literal["text", "data"] = "text"
    text: str | None = None
    data: dict[str, Any] | None = None


class Message(Wire):
    kind: Literal["message"] = "message"
    role: Literal["user", "agent"] = "user"
    parts: list[Part]
    message_id: str = Field(default_factory=new_id)
    context_id: str | None = None
    task_id: str | None = None

    @property
    def text(self) -> str:
        return "\n".join(p.text for p in self.parts if p.kind == "text" and p.text)

    @property
    def data(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for p in self.parts:
            if p.kind == "data" and p.data:
                out.update(p.data)
        return out


class TaskStatus(Wire):
    state: TaskState
    message: Message | None = None
    timestamp: str = Field(default_factory=now)


class Artifact(Wire):
    artifact_id: str = Field(default_factory=new_id)
    name: str | None = None
    parts: list[Part]


class Task(Wire):
    kind: Literal["task"] = "task"
    id: str = Field(default_factory=new_id)
    context_id: str = Field(default_factory=new_id)
    status: TaskStatus
    artifacts: list[Artifact] = []
    history: list[Message] = []


class TaskStatusUpdateEvent(Wire):
    kind: Literal["status-update"] = "status-update"
    task_id: str
    context_id: str
    status: TaskStatus
    final: bool = False


class TaskArtifactUpdateEvent(Wire):
    kind: Literal["artifact-update"] = "artifact-update"
    task_id: str
    context_id: str
    artifact: Artifact


class Skill(Wire):
    id: str
    name: str
    description: str
    tags: list[str] = []
    examples: list[str] = []


class Capabilities(Wire):
    streaming: bool = True
    push_notifications: bool = False


class AgentCard(Wire):
    name: str
    description: str
    url: str
    version: str = "1.0.0"
    protocol_version: str = PROTOCOL_VERSION
    preferred_transport: str = "JSONRPC"
    capabilities: Capabilities = Capabilities()
    default_input_modes: list[str] = ["text/plain", "application/json"]
    default_output_modes: list[str] = ["text/plain", "application/json"]
    skills: list[Skill]


def text_message(
    text: str,
    role: Literal["user", "agent"] = "agent",
    data: dict[str, Any] | None = None,
    **kw: Any,
) -> Message:
    parts = [Part(kind="text", text=text)]
    if data:
        parts.append(Part(kind="data", data=data))
    return Message(role=role, parts=parts, **kw)
