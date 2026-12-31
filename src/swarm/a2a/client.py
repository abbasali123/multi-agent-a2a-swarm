"""A2A client: fetch an agent card, send messages, stream events, poll and cancel tasks."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx

from swarm.a2a import models as m


class A2AError(Exception):
    """The peer answered with a JSON-RPC error."""

    def __init__(self, code: int, message: str):
        super().__init__(f"[{code}] {message}")
        self.code, self.message = code, message


class PeerUnavailable(Exception):
    """The peer could not be reached, timed out, or answered with a server error."""


class A2AClient:
    def __init__(
        self,
        base_url: str,
        timeout: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.http = httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=transport)

    async def aclose(self) -> None:
        await self.http.aclose()

    async def card(self) -> m.AgentCard:
        try:
            r = await self.http.get("/.well-known/agent-card.json")
            r.raise_for_status()
            return m.AgentCard.model_validate(r.json())
        except (httpx.HTTPError, ValueError) as e:
            raise PeerUnavailable(f"{self.base_url}: {e}") from e

    async def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        try:
            r = await self.http.post(
                "/", json={"jsonrpc": "2.0", "id": m.new_id(), "method": method, "params": params}
            )
        except httpx.HTTPError as e:
            raise PeerUnavailable(f"{self.base_url}: {type(e).__name__} {e}") from e
        if r.status_code >= 500:
            raise PeerUnavailable(f"{self.base_url}: HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError as e:
            raise PeerUnavailable(f"{self.base_url}: not JSON") from e
        if "error" in body:
            raise A2AError(body["error"]["code"], body["error"]["message"])
        return body["result"]

    @staticmethod
    def _message(
        text: str, data: dict[str, Any] | None, context_id: str | None, task_id: str | None
    ) -> m.Message:
        return m.text_message(text, role="user", data=data, context_id=context_id, task_id=task_id)

    async def send(self, text: str, data: dict[str, Any] | None = None, *, context_id: str | None = None,
                   task_id: str | None = None, blocking: bool = True) -> m.Task:  # fmt: skip
        params = {
            "message": self._message(text, data, context_id, task_id).dump(),
            "configuration": {"blocking": blocking},
        }
        return m.Task.model_validate(await self._rpc("message/send", params))

    async def get_task(self, task_id: str) -> m.Task:
        return m.Task.model_validate(await self._rpc("tasks/get", {"id": task_id}))

    async def cancel(self, task_id: str) -> m.Task:
        return m.Task.model_validate(await self._rpc("tasks/cancel", {"id": task_id}))

    async def stream(self, text: str, data: dict[str, Any] | None = None, *, context_id: str | None = None,
                     task_id: str | None = None) -> AsyncIterator[dict[str, Any]]:  # fmt: skip
        body = {
            "jsonrpc": "2.0",
            "id": m.new_id(),
            "method": "message/stream",
            "params": {"message": self._message(text, data, context_id, task_id).dump()},
        }
        try:
            async with self.http.stream("POST", "/", json=body) as r:
                if r.status_code >= 500:
                    raise PeerUnavailable(f"{self.base_url}: HTTP {r.status_code}")
                if "text/event-stream" not in r.headers.get("content-type", ""):
                    err = (await r.aread()).decode()
                    payload = json.loads(err).get("error", {})
                    raise A2AError(
                        payload.get("code", m.INTERNAL_ERROR),
                        payload.get("message", "stream refused"),
                    )
                async for line in r.aiter_lines():
                    if line.startswith("data:"):
                        frame = json.loads(line[5:])
                        if "error" in frame:
                            raise A2AError(frame["error"]["code"], frame["error"]["message"])
                        yield frame["result"]
        except httpx.HTTPError as e:
            raise PeerUnavailable(f"{self.base_url}: {type(e).__name__} {e}") from e


def task_text(task: m.Task) -> str:
    """The agent's answer: the last agent message on the task."""
    msg = task.status.message
    return msg.text if msg else ""


def task_data(task: m.Task) -> dict[str, Any]:
    msg = task.status.message
    return msg.data if msg else {}
