"""Discovery and calling of peer agents: agent cards, health, retries, timeouts and a circuit breaker."""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from swarm.a2a import models as m
from swarm.a2a.client import A2AClient, A2AError, PeerUnavailable
from swarm.config import Settings
from swarm.models import AgentResult

OnProgress = Callable[[str], Awaitable[None]]


@dataclass
class Peer:
    url: str
    client: A2AClient
    card: m.AgentCard | None = None
    error: str | None = None
    failures: int = 0
    opened_at: float | None = None
    last_ok: float | None = None
    calls: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def name(self) -> str:
        return self.card.name if self.card else self.url


class Registry:
    def __init__(
        self, settings: Settings, transports: dict[str, httpx.AsyncBaseTransport] | None = None
    ):
        self.s = settings
        self.peers: dict[str, Peer] = {}  # keyed by URL until a card tells us the name
        for url in settings.urls:
            self.peers[url] = Peer(
                url,
                A2AClient(
                    url, timeout=settings.peer_timeout_s, transport=(transports or {}).get(url)
                ),
            )

    async def close(self) -> None:
        await asyncio.gather(
            *(p.client.aclose() for p in self.peers.values()), return_exceptions=True
        )

    # ------------------------------------------------------------------ discovery
    async def refresh(self) -> None:
        async def one(p: Peer) -> None:
            try:
                p.card, p.error = await p.client.card(), None
            except PeerUnavailable as e:
                p.error = str(e)

        await asyncio.gather(*(one(p) for p in self.peers.values()))

    def by_name(self, name: str) -> Peer | None:
        return next((p for p in self.peers.values() if p.card and p.card.name == name), None)

    def catalog(self) -> list[tuple[str, m.Skill]]:
        """Every skill of every agent we have a card for, as (agent name, skill)."""
        return [(p.card.name, sk) for p in self.peers.values() if p.card for sk in p.card.skills]

    # ------------------------------------------------------------------ circuit breaker
    def breaker_state(self, p: Peer) -> str:
        if p.opened_at is None:
            return "closed"
        return (
            "half-open" if time.monotonic() - p.opened_at >= self.s.breaker_cooldown_s else "open"
        )

    def _record(self, p: Peer, ok: bool) -> None:
        if ok:
            p.failures, p.opened_at, p.last_ok = 0, None, time.time()
            return
        p.failures += 1
        if p.failures >= self.s.breaker_threshold:
            p.opened_at = (
                time.monotonic()
            )  # (re)open: a failed half-open trial restarts the cooldown

    def status(self) -> list[dict[str, Any]]:
        out = []
        for p in self.peers.values():
            out.append({"name": p.card.name if p.card else None, "url": p.url, "up": p.card is not None and p.error is None, "error": p.error,
                        "breaker": self.breaker_state(p), "failures": p.failures, "calls": p.calls, "card": p.card.dump() if p.card else None})  # fmt: skip
        return sorted(out, key=lambda x: x["name"] or x["url"])

    # ------------------------------------------------------------------ chaos (demo / drills)
    async def set_chaos(self, name: str, mode: str, delay_s: float = 8.0) -> dict[str, Any]:
        p = self.by_name(name)
        if p is None:
            raise KeyError(name)
        headers = {"X-API-Key": self.s.api_key.get_secret_value()} if self.s.api_key else {}
        r = await p.client.http.post(
            "/_admin/chaos", json={"mode": mode, "delay_s": delay_s}, headers=headers
        )
        r.raise_for_status()
        return r.json()

    # ------------------------------------------------------------------ calling a peer
    async def call(self, name: str, request: str, brief: dict[str, Any], *, task_id: str | None = None, context_id: str | None = None,
                   on_progress: OnProgress | None = None) -> AgentResult:  # fmt: skip
        """Send one A2A message and follow the task to its end. Never raises: failures become the result's state."""
        res = AgentResult(
            agent=name,
            request=request,
            state="working",
            started_at=time.time(),
            task_id=task_id,
            context_id=context_id,
        )
        p = self.by_name(name)
        if p is None:
            return self._done(res, "unavailable", error="agent is not registered")
        if self.breaker_state(p) == "open":
            return self._done(
                res,
                "unavailable",
                error=f"circuit open after {p.failures} consecutive failures; skipping the call",
            )
        p.calls += 1
        last, last_state = "", "unavailable"
        for attempt in range(1, self.s.peer_retries + 2):
            res.attempts = attempt
            try:
                async with asyncio.timeout(self.s.peer_timeout_s):
                    await self._follow(p, res, request, brief, on_progress)
                if res.state == "failed":
                    raise PeerUnavailable(res.error or "task failed")
                self._record(p, True)
                res.duration_s = round(time.time() - (res.started_at or time.time()), 3)
                return res
            except (PeerUnavailable, TimeoutError) as e:
                last = "timed out" if isinstance(e, TimeoutError) else str(e)
                last_state = "failed" if res.state == "failed" else "unavailable"
                self._record(p, False)
                if self.breaker_state(p) == "open":
                    break
                await asyncio.sleep(min(0.2 * attempt, 1.0))
            except A2AError as e:  # the peer understood us and said no: retrying will not help
                self._record(p, False)
                return self._done(res, "failed", error=str(e))
        if res.task_id and "timed out" in last:
            asyncio.create_task(self._cancel_quietly(p, res.task_id))
        return self._done(res, last_state, error=last)

    @staticmethod
    async def _cancel_quietly(p: Peer, task_id: str) -> None:
        with contextlib.suppress(Exception):  # best effort
            await p.client.cancel(task_id)

    @staticmethod
    def _done(res: AgentResult, state: str, error: str | None = None) -> AgentResult:
        res.state, res.error = state, error  # type: ignore[assignment]
        res.duration_s = round(time.time() - (res.started_at or time.time()), 3)
        return res

    async def _follow(
        self,
        p: Peer,
        res: AgentResult,
        request: str,
        brief: dict[str, Any],
        on_progress: OnProgress | None,
    ) -> None:
        final: dict[str, Any] | None = None
        async for ev in p.client.stream(
            request, {"brief": brief}, context_id=res.context_id, task_id=res.task_id
        ):
            if ev["kind"] == "task":
                res.task_id, res.context_id = ev["id"], ev["contextId"]
            elif ev["kind"] == "status-update":
                msg = (ev["status"].get("message") or {}).get("parts") or []
                text = next((x.get("text") for x in msg if x.get("kind") == "text"), None)
                if ev["final"]:
                    final = ev
                elif text and on_progress:
                    await on_progress(text)
        if final is None:
            raise PeerUnavailable(f"{p.url}: stream ended without a final status")
        state = final["status"]["state"]
        parts = (final["status"].get("message") or {}).get("parts") or []
        res.text = next((x["text"] for x in parts if x.get("kind") == "text" and x.get("text")), "")
        res.data = next((x["data"] for x in parts if x.get("kind") == "data" and x.get("data")), {})
        res.tool_calls = res.data.get("tool_calls", [])
        res.state = state if state in ("completed", "input-required", "failed") else "failed"  # type: ignore[assignment]
        if res.state == "failed":
            res.error = res.text or f"task {state}"
