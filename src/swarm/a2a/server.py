"""Turn an `AgentHandler` into an A2A server: agent card, JSON-RPC (`message/send`, `message/stream`,
`tasks/get`, `tasks/cancel`) and in-memory task management."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from swarm.a2a import models as m

log = logging.getLogger("swarm.a2a")


@dataclass
class Reply:
    text: str
    data: dict[str, Any] | None = None
    state: m.TaskState = (
        "completed"  # "input-required" asks the caller a question; "failed" reports an error
    )


class TaskContext:
    def __init__(self, task: m.Task, publish):
        self.task, self._publish = task, publish

    @property
    def history(self) -> list[m.Message]:
        return self.task.history

    async def progress(self, text: str) -> None:
        """Stream a status update while working."""
        await self._publish(m.TaskStatusUpdateEvent(
            task_id=self.task.id, context_id=self.task.context_id,
            status=m.TaskStatus(state="working", message=m.text_message(text)),
        ))  # fmt: skip


class AgentHandler(Protocol):
    async def run(self, message: m.Message, ctx: TaskContext) -> Reply: ...


@dataclass
class _Record:
    task: m.Task
    runner: asyncio.Task | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)
    subscribers: list[asyncio.Queue] = field(default_factory=list)


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None):
        self.code, self.message, self.data = code, message, data


class A2AServer:
    def __init__(self, card: m.AgentCard, handler: AgentHandler, max_tasks: int = 500):
        self.card, self.handler, self.max_tasks = card, handler, max_tasks
        self.tasks: dict[str, _Record] = {}

    # ------------------------------------------------------------------ task lifecycle
    async def _publish(self, rec: _Record, event: m.Wire) -> None:
        if isinstance(event, m.TaskStatusUpdateEvent):
            rec.task.status = event.status
        for q in list(rec.subscribers):
            q.put_nowait(event)

    def _evict(self) -> None:
        if len(self.tasks) < self.max_tasks:
            return
        for tid in [t for t, r in self.tasks.items() if r.done.is_set()][
            : self.max_tasks // 10 or 1
        ]:
            self.tasks.pop(tid, None)

    def _start(self, message: m.Message) -> _Record:
        rec = self.tasks.get(message.task_id) if message.task_id else None
        if message.task_id and rec is None:
            raise RpcError(m.TASK_NOT_FOUND, f"task {message.task_id} not found")
        if rec is not None:
            if rec.task.status.state != "input-required":
                raise RpcError(
                    m.INVALID_PARAMS,
                    f"task is {rec.task.status.state}, it is not waiting for input",
                )
            rec.done = asyncio.Event()
        else:
            self._evict()
            task = m.Task(
                context_id=message.context_id or m.new_id(), status=m.TaskStatus(state="submitted")
            )
            rec = self.tasks[task.id] = _Record(task)
            message.task_id, message.context_id = task.id, task.context_id
        message.task_id, message.context_id = rec.task.id, rec.task.context_id
        rec.task.history.append(message)
        rec.runner = asyncio.create_task(self._run(rec, message))
        return rec

    async def _run(self, rec: _Record, message: m.Message) -> None:
        task = rec.task
        await self._publish(
            rec,
            m.TaskStatusUpdateEvent(
                task_id=task.id, context_id=task.context_id, status=m.TaskStatus(state="working")
            ),
        )
        try:
            reply = await self.handler.run(
                message, TaskContext(task, lambda e: self._publish(rec, e))
            )
            agent_msg = m.text_message(
                reply.text, data=reply.data, task_id=task.id, context_id=task.context_id
            )
            task.history.append(agent_msg)
            if reply.state == "completed":
                art = m.Artifact(name="result", parts=agent_msg.parts)
                task.artifacts.append(art)
                await self._publish(
                    rec,
                    m.TaskArtifactUpdateEvent(
                        task_id=task.id, context_id=task.context_id, artifact=art
                    ),
                )
            state: m.TaskState = reply.state
            status = m.TaskStatus(state=state, message=agent_msg)
        except asyncio.CancelledError:
            status = m.TaskStatus(
                state="canceled", message=m.text_message("Cancelled by the caller.")
            )
        except Exception as e:  # a crashing handler is a failed task, not a crashed server
            log.exception("handler failed")
            status = m.TaskStatus(
                state="failed", message=m.text_message(f"{type(e).__name__}: {e}")
            )
        await self._publish(rec, m.TaskStatusUpdateEvent(
            task_id=task.id, context_id=task.context_id, status=status, final=status.state != "working",
        ))  # fmt: skip
        rec.done.set()

    # ------------------------------------------------------------------ rpc methods
    @staticmethod
    def _params(params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise RpcError(m.INVALID_PARAMS, "params must be an object")
        return params

    @staticmethod
    def _message(params: dict[str, Any]) -> m.Message:
        try:
            msg = m.Message.model_validate(params.get("message"))
        except ValidationError as e:
            raise RpcError(
                m.INVALID_PARAMS,
                "invalid message",
                e.errors(include_url=False, include_context=False),
            ) from e
        if not msg.parts:
            raise RpcError(m.INVALID_PARAMS, "message has no parts")
        return msg

    def _get(self, task_id: Any) -> _Record:
        rec = self.tasks.get(task_id) if isinstance(task_id, str) else None
        if rec is None:
            raise RpcError(m.TASK_NOT_FOUND, f"task {task_id} not found")
        return rec

    async def rpc_message_send(self, params: Any) -> dict[str, Any]:
        p = self._params(params)
        rec = self._start(self._message(p))
        if (p.get("configuration") or {}).get("blocking", True):
            await rec.done.wait()
        return rec.task.dump()

    async def rpc_tasks_get(self, params: Any) -> dict[str, Any]:
        p = self._params(params)
        task = self._get(p.get("id")).task.model_copy(deep=True)
        if isinstance(p.get("historyLength"), int):
            task.history = task.history[-p["historyLength"] :] if p["historyLength"] else []
        return task.dump()

    async def rpc_tasks_cancel(self, params: Any) -> dict[str, Any]:
        rec = self._get(self._params(params).get("id"))
        if rec.task.status.state in m.FINAL_STATES:
            raise RpcError(m.TASK_NOT_CANCELABLE, f"task is already {rec.task.status.state}")
        if rec.runner:
            rec.runner.cancel()
        await rec.done.wait()
        return rec.task.dump()

    async def stream(self, rpc_id: Any, params: Any) -> AsyncIterator[str]:
        rec = self._start(self._message(self._params(params)))
        q: asyncio.Queue = asyncio.Queue()
        rec.subscribers.append(q)

        def frame(result: dict[str, Any]) -> str:
            return f"data: {json.dumps({'jsonrpc': '2.0', 'id': rpc_id, 'result': result})}\n\n"

        try:
            yield frame(rec.task.dump())
            while True:
                event = await q.get()
                yield frame(event.dump())
                if isinstance(event, m.TaskStatusUpdateEvent) and event.final:
                    return
        finally:
            rec.subscribers.remove(q)

    async def dispatch(self, body: Any) -> dict[str, Any]:
        rpc_id = body.get("id") if isinstance(body, dict) else None
        try:
            if (
                not isinstance(body, dict)
                or body.get("jsonrpc") != "2.0"
                or not isinstance(body.get("method"), str)
            ):
                raise RpcError(m.INVALID_REQUEST, "not a JSON-RPC 2.0 request")
            fn = {
                "message/send": self.rpc_message_send,
                "tasks/get": self.rpc_tasks_get,
                "tasks/cancel": self.rpc_tasks_cancel,
            }.get(body["method"])
            if fn is None:
                raise RpcError(m.METHOD_NOT_FOUND, f"method {body['method']} not found")
            return {"jsonrpc": "2.0", "id": rpc_id, "result": await fn(body.get("params"))}
        except RpcError as e:
            err: dict[str, Any] = {"code": e.code, "message": e.message}
            if e.data is not None:
                err["data"] = e.data
            return {"jsonrpc": "2.0", "id": rpc_id, "error": err}


def build_a2a_app(
    card: m.AgentCard, handler: AgentHandler, *, title: str | None = None
) -> tuple[FastAPI, A2AServer]:
    server = A2AServer(card, handler)
    app = FastAPI(title=title or card.name)

    @app.get("/.well-known/agent-card.json")
    @app.get("/.well-known/agent.json")
    async def agent_card() -> JSONResponse:
        return JSONResponse(server.card.dump())

    @app.get("/health")
    async def health() -> dict[str, Any]:
        return {"status": "ok", "agent": card.name, "tasks": len(server.tasks)}

    @app.post("/")
    async def rpc(request: Request):
        try:
            body = await request.json()
        except ValueError:
            return JSONResponse(
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": m.PARSE_ERROR, "message": "invalid JSON"},
                }
            )
        if isinstance(body, dict) and body.get("method") == "message/stream":
            try:
                server._message(
                    server._params(body.get("params"))
                )  # validate before opening the stream
            except RpcError as e:
                return JSONResponse(
                    {
                        "jsonrpc": "2.0",
                        "id": body.get("id"),
                        "error": {"code": e.code, "message": e.message},
                    }
                )
            return StreamingResponse(
                server.stream(body.get("id"), body.get("params")), media_type="text/event-stream"
            )
        return JSONResponse(await server.dispatch(body))

    return app, server
