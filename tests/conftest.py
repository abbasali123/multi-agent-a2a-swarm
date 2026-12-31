from __future__ import annotations

from contextlib import asynccontextmanager

import httpx

from swarm.a2a.client import A2AClient
from swarm.agents.service import create_agent_app
from swarm.config import Settings


@asynccontextmanager
async def agent_client(name: str, settings: Settings | None = None, llm=None):
    """An agent service running in-process: its real lifespan (MCP server + LangGraph loop) and A2A routes."""
    app, server, chaos = create_agent_app(name, settings or Settings(openai_api_key=None), llm=llm)
    async with app.router.lifespan_context(app):
        client = A2AClient(f"http://{name}", transport=httpx.ASGITransport(app=app))
        client.app, client.chaos, client.server = app, chaos, server  # type: ignore[attr-defined]
        yield client
        await client.aclose()


# ---- a whole swarm in one process -------------------------------------------------------------------
from contextlib import AsyncExitStack  # noqa: E402

from swarm.agents.specs import SPECS  # noqa: E402
from swarm.supervisor.common import RunCtx  # noqa: E402
from swarm.supervisor.registry import Registry  # noqa: E402


class Swarm:
    def __init__(self, registry: Registry, apps: dict, events: list):
        self.registry, self.apps, self.events = registry, apps, events

    def chaos(self, agent: str, mode: str, delay_s: float = 0.0) -> None:
        c = self.apps[agent][2]
        c.mode, c.delay_s = mode, delay_s

    def ctx(self) -> RunCtx:
        async def emit(kind, message, agent=None, data=None):
            self.events.append((kind, agent, message))

        return RunCtx(self.registry, emit)


def _leaf(e: BaseException) -> BaseException:
    while isinstance(e, BaseExceptionGroup):
        e = e.exceptions[0]
    return e


@asynccontextmanager
async def swarm_env(**overrides):
    """Unwraps the anyio exception groups that MCP's task groups wrap a test's own failure in."""
    try:
        async with _swarm_env(**overrides) as sw:
            yield sw
    except BaseExceptionGroup as eg:
        raise _leaf(eg) from None


@asynccontextmanager
async def _swarm_env(**overrides):
    """All four agent services and a registry that reaches them over in-process HTTP."""
    settings = Settings(
        openai_api_key=None, agent_urls=",".join(f"http://{n}" for n in SPECS), **overrides
    )
    async with AsyncExitStack() as stack:
        apps, transports = {}, {}
        for n in SPECS:
            app, server, chaos = create_agent_app(n, settings)
            await stack.enter_async_context(app.router.lifespan_context(app))
            apps[n] = (app, server, chaos)
            transports[f"http://{n}"] = httpx.ASGITransport(app=app)
        registry = Registry(settings, transports)
        await registry.refresh()
        yield Swarm(registry, apps, [])
        await registry.close()
