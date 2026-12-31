"""Build one agent service: an A2A server around a LangGraph ReAct loop whose tools come from the agent's MCP server."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from langchain_core.language_models import BaseChatModel
from langchain_mcp_adapters.tools import load_mcp_tools
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import BaseModel

from swarm.a2a import models as m
from swarm.a2a.server import A2AServer, Reply, TaskContext, build_a2a_app
from swarm.agents import data
from swarm.agents.graph import build_react, run_react
from swarm.agents.llm import get_agent_model
from swarm.agents.mcp_tools import SERVERS
from swarm.agents.specs import SPECS, AgentSpec
from swarm.briefs import parse_brief
from swarm.config import Settings, get_settings
from swarm.models import Brief

log = logging.getLogger("swarm.agent")


class Chaos(BaseModel):
    """Fault injection for demos and drills. `down` answers 503, `slow` adds latency, `error` fails tasks."""

    mode: str = "none"  # none | down | slow | error
    delay_s: float = 8.0


class ToolAgent:
    def __init__(self, spec: AgentSpec, graph: Any, chaos: Chaos):
        self.spec, self.graph, self.chaos = spec, graph, chaos
        self.pending: dict[
            str, tuple[str, Brief]
        ] = {}  # task id -> (field we asked about, brief so far)

    def _brief(self, message: m.Message) -> Brief:
        task_id = message.task_id or ""
        if task_id in self.pending:  # the caller is answering our question
            field, brief = self.pending.pop(task_id)
            answer = message.text.strip()
            parsed = parse_brief(answer)
            if getattr(parsed, field, None) not in (None, "", []):
                return brief.model_copy(update={field: getattr(parsed, field)})
            if field in ("origin", "destination"):
                return brief.model_copy(update={field: answer.title()})
            return brief
        raw = message.data.get("brief")
        return Brief.model_validate(raw) if raw else parse_brief(message.text)

    def _trip(self, b: Brief) -> dict[str, Any]:
        t = b.model_dump()
        rate_to_usd = 1 / data.RATES_USD.get(b.currency, 1.0)
        if b.budget and self.spec.name == "hotels":
            t["hotel_budget_per_night"] = round(
                0.45 * b.budget * rate_to_usd / b.nights / max(1, math.ceil(b.travelers / 2))
            )
        if self.spec.name == "currency" and b.destination:
            t["target_currency"] = data.city_info(b.destination)["currency"]
            if t["target_currency"] == b.currency:
                t["target_currency"] = "USD" if b.currency != "USD" else "EUR"
        return t

    async def run(self, message: m.Message, ctx: TaskContext) -> Reply:
        if self.chaos.mode == "slow":
            await asyncio.sleep(self.chaos.delay_s)
        if self.chaos.mode == "error":
            raise RuntimeError("injected failure")
        brief = self._brief(message)
        need = self.spec.required(brief)
        if need:
            self.pending[message.task_id or ""] = (need[0], brief)
            return Reply(need[1], data={"missing": need[0]}, state="input-required")
        trip = self._trip(brief)
        await ctx.progress(f"{self.spec.title} started for {brief.destination or 'the trip'}")
        text, trace = await run_react(
            self.graph, f"REQUEST: {message.text}\nTRIP: {json.dumps(trip)}", ctx.progress
        )
        return Reply(
            text or "No answer.",
            data={"agent": self.spec.name, "tool_calls": trace, "brief": brief.model_dump()},
        )


class LazyHandler:
    def __init__(self) -> None:
        self.inner: ToolAgent | None = None

    async def run(self, message: m.Message, ctx: TaskContext) -> Reply:
        if self.inner is None:
            raise RuntimeError("agent is still starting")
        return await self.inner.run(message, ctx)


def card_for(spec: AgentSpec, url: str) -> m.AgentCard:
    return m.AgentCard(name=spec.name, description=spec.description, url=url, skills=spec.skills)


def create_agent_app(
    name: str,
    settings: Settings | None = None,
    llm: BaseChatModel | None = None,
    port: int | None = None,
) -> tuple[FastAPI, A2AServer, Chaos]:
    s = settings or get_settings()
    spec = SPECS[name]
    url = (s.public_url or f"http://localhost:{port or spec.port}").rstrip("/")
    handler, chaos = LazyHandler(), Chaos()
    server_mcp = SERVERS[name]()
    mcp_http = server_mcp.streamable_http_app()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(server_mcp.session_manager.run())
            session = await stack.enter_async_context(
                create_connected_server_and_client_session(server_mcp._mcp_server)
            )
            tools = await load_mcp_tools(session)
            log.info("agent %s up with MCP tools: %s", name, [t.name for t in tools])
            handler.inner = ToolAgent(
                spec, build_react(llm or get_agent_model(s), tools, spec.system), chaos
            )
            app.state.tools = [t.name for t in tools]
            yield

    app, a2a = build_a2a_app(card_for(spec, url), handler, title=spec.title)
    app.router.lifespan_context = lifespan
    app.mount("/tools", mcp_http)  # the same tools over MCP streamable HTTP: /tools/mcp

    @app.middleware("http")
    async def inject_faults(request: Request, call_next):
        if request.method == "POST" and request.url.path == "/":
            if chaos.mode == "down":
                return JSONResponse({"error": "injected outage"}, status_code=503)
            if chaos.mode == "slow":
                await asyncio.sleep(chaos.delay_s)
        return await call_next(request)

    def guard(key: str | None) -> None:
        if s.api_key and key != s.api_key.get_secret_value():
            raise HTTPException(401, "invalid or missing API key")

    @app.get("/_admin/chaos")
    async def get_chaos() -> Chaos:
        return chaos

    @app.post("/_admin/chaos")
    async def set_chaos(body: Chaos, x_api_key: str | None = Header(default=None)) -> Chaos:
        guard(x_api_key)
        if body.mode not in ("none", "down", "slow", "error"):
            raise HTTPException(422, "mode must be none, down, slow or error")
        chaos.mode, chaos.delay_s = body.mode, body.delay_s
        return chaos

    return app, a2a, chaos
