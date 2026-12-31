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
