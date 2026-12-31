"""The supervisor's HTTP API: runs, agent registry, comparison report."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from swarm import __version__
from swarm.compare import run_comparison, to_markdown
from swarm.config import Settings, get_settings
from swarm.supervisor.lg import LangGraphSupervisor
from swarm.supervisor.pai import PydanticAISupervisor
from swarm.supervisor.registry import Registry
from swarm.supervisor.runs import RunManager, Store

log = logging.getLogger("swarm.supervisor")


class RunIn(BaseModel):
    prompt: str = Field(min_length=3, max_length=2000)
    framework: Literal["langgraph", "pydanticai"] = "langgraph"


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class ChaosIn(BaseModel):
    mode: Literal["none", "down", "slow", "error"]
    delay_s: float = Field(default=8.0, ge=0, le=60)


def create_app(
    settings: Settings | None = None, registry: Registry | None = None, store: Store | None = None
) -> FastAPI:
    s = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        reg = registry or Registry(s)
        await reg.refresh()
        st = store or Store(s.db_path)
        sups = {"langgraph": LangGraphSupervisor(s), "pydanticai": PydanticAISupervisor(s)}
        app.state.registry, app.state.store, app.state.supervisors = reg, st, sups
        app.state.runs = RunManager(st, reg, sups)  # type: ignore[arg-type]
        app.state.compare = {"running": False, "error": None}

        async def rediscover() -> None:  # agents may start after us, or come back after a crash
            while True:
                await asyncio.sleep(15)
                await reg.refresh()

        watcher = asyncio.create_task(rediscover())
        yield
        watcher.cancel()
        if not registry:
            await reg.close()

    app = FastAPI(title="Swarm supervisor", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[o.strip() for o in s.cors_origins.split(",") if o.strip()],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def auth(
        x_api_key: str | None = Header(default=None), api_key: str | None = Query(default=None)
    ) -> None:
        if s.api_key and (x_api_key or api_key) != s.api_key.get_secret_value():
            raise HTTPException(401, "invalid or missing API key")

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        peers = request.app.state.registry.status()
        return {
            "status": "ok",
            "version": __version__,
            "agents_up": sum(p["up"] for p in peers),
            "agents_total": len(peers),
        }

    @app.get("/api/config", dependencies=[Depends(auth)])
    async def config() -> dict[str, Any]:
        return {"model": s.llm_model if s.use_real_llm else "rule-based", "peer_timeout_s": s.peer_timeout_s, "peer_retries": s.peer_retries,
                "breaker_threshold": s.breaker_threshold, "breaker_cooldown_s": s.breaker_cooldown_s, "frameworks": ["langgraph", "pydanticai"]}  # fmt: skip

    # ------------------------------------------------------------------ agents
    @app.get("/api/agents", dependencies=[Depends(auth)])
    async def agents(request: Request) -> list[dict[str, Any]]:
        return request.app.state.registry.status()

    @app.post("/api/agents/refresh", dependencies=[Depends(auth)])
    async def refresh(request: Request) -> list[dict[str, Any]]:
        await request.app.state.registry.refresh()
        return request.app.state.registry.status()

    @app.post("/api/agents/{name}/chaos", dependencies=[Depends(auth)])
    async def chaos(name: str, body: ChaosIn, request: Request) -> dict[str, Any]:
        try:
            return await request.app.state.registry.set_chaos(name, body.mode, body.delay_s)
        except KeyError:
            raise HTTPException(404, f"no agent named {name}") from None

    # ------------------------------------------------------------------ runs
    @app.post("/api/runs", status_code=202, dependencies=[Depends(auth)])
    async def create_run(body: RunIn, request: Request) -> dict[str, Any]:
        return await request.app.state.runs.start(body.prompt, body.framework)

    @app.get("/api/runs", dependencies=[Depends(auth)])
    async def list_runs(request: Request, limit: int = Query(50, le=200)) -> list[dict[str, Any]]:
        return request.app.state.store.list(limit)

    @app.get("/api/runs/{rid}", dependencies=[Depends(auth)])
    async def get_run(rid: str, request: Request) -> dict[str, Any]:
        run = request.app.state.store.get(rid)
        if not run:
            raise HTTPException(404, "run not found")
        return run

    @app.post("/api/runs/{rid}/reply", status_code=202, dependencies=[Depends(auth)])
    async def reply(rid: str, body: ReplyIn, request: Request) -> dict[str, Any]:
        try:
            return await request.app.state.runs.reply(rid, body.text)
        except KeyError:
            raise HTTPException(404, "run not found") from None
        except ValueError as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/api/runs/{rid}/stream", dependencies=[Depends(auth)])
    async def stream(rid: str, request: Request, after: int = 0) -> StreamingResponse:
        runs: RunManager = request.app.state.runs
        if not request.app.state.store.get(rid):
            raise HTTPException(404, "run not found")

        async def gen() -> AsyncIterator[str]:
            async for ev in runs.follow(rid, after):
                if await request.is_disconnected():
                    return
                if ev is None:
                    run = request.app.state.store.get(rid)
                    yield f"event: done\ndata: {json.dumps({'status': run['status']})}\n\n"
                    return
                yield f"id: {ev['seq']}\nevent: event\ndata: {json.dumps(ev)}\n\n"

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ------------------------------------------------------------------ comparison
    async def _compare(app: FastAPI) -> None:
        st = app.state.compare
        st.update(running=True, error=None)
        try:
            mode = "openai" if s.use_real_llm else "offline"
            report = await run_comparison(app.state.registry, app.state.supervisors, mode)
            report["markdown"] = to_markdown(report)
            app.state.store.save_report(report)
        except Exception as e:
            log.exception("comparison failed")
            st["error"] = f"{type(e).__name__}: {e}"
        finally:
            st["running"] = False

    @app.get("/api/compare", dependencies=[Depends(auth)])
    async def get_compare(request: Request) -> dict[str, Any]:
        return {"report": request.app.state.store.latest_report(), **request.app.state.compare}

    @app.post("/api/compare/run", status_code=202, dependencies=[Depends(auth)])
    async def start_compare(request: Request) -> dict[str, Any]:
        if request.app.state.compare["running"]:
            raise HTTPException(409, "a comparison is already running")
        request.app.state.compare["running"] = True
        asyncio.create_task(_compare(request.app))
        return {"started": True}

    return app
