from __future__ import annotations

import asyncio

import httpx
from conftest import swarm_env

from swarm.compare import SCENARIOS, run_comparison, to_markdown
from swarm.config import Settings
from swarm.supervisor.api import create_app
from swarm.supervisor.lg import LangGraphSupervisor
from swarm.supervisor.pai import PydanticAISupervisor
from swarm.supervisor.runs import Store

FULL = "Plan a 4 night trip from London to Paris in March for 2 people, budget $3000. We love art and food."


class Api:
    def __init__(self, sw, c):
        self.sw, self.c = sw, c

    async def wait(self, rid: str, *statuses: str, tries: int = 100) -> dict:
        for _ in range(tries):
            run = (await self.c.get(f"/api/runs/{rid}")).json()
            if run["status"] in statuses:
                return run
            await asyncio.sleep(0.05)
        raise AssertionError(f"{rid} stuck at {run['status']}")


from contextlib import asynccontextmanager  # noqa: E402


@asynccontextmanager
async def api(**overrides):
    async with swarm_env(**overrides) as sw:
        app = create_app(sw.registry.s, registry=sw.registry, store=Store(":memory:"))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t"
            ) as c:
                yield Api(sw, c)


async def test_health_config_agents():
    async with api() as a:
        h = (await a.c.get("/api/health")).json()
        assert h["agents_up"] == 4 and h["agents_total"] == 4
        assert (await a.c.get("/api/config")).json()["model"] == "rule-based"
        agents = (await a.c.get("/api/agents")).json()
        assert [x["name"] for x in agents] == ["activities", "currency", "flights", "hotels"]
        assert agents[0]["card"]["skills"] and agents[0]["breaker"] == "closed"


async def test_run_lifecycle_and_event_log():
    async with api() as a:
        for fw in ("langgraph", "pydanticai"):
            r = await a.c.post("/api/runs", json={"prompt": FULL, "framework": fw})
            assert r.status_code == 202
            run = await a.wait(r.json()["id"], "completed")
            assert run["framework"] == fw and run["result"]["answer"].startswith("# London → Paris")
            kinds = [e["kind"] for e in run["events"]]
            assert kinds[0] == "run.started" and "select" in kinds and kinds[-1] == "run.completed"
            assert {e["agent"] for e in run["events"] if e["kind"] == "agent.done"} == {
                "flights",
                "hotels",
                "activities",
                "currency",
            }
        listed = (await a.c.get("/api/runs")).json()
        assert len(listed) == 2 and isinstance(listed[0]["events"], int)


async def test_input_required_then_reply():
    async with api() as a:
        rid = (
            await a.c.post(
                "/api/runs", json={"prompt": "Plan a 3 night trip to Paris, we like history"}
            )
        ).json()["id"]
        run = await a.wait(rid, "input-required")
        assert run["result"]["pending_question"]["agent"] == "flights"
        assert (
            await a.c.post(f"/api/runs/{rid}/reply", json={"text": "Berlin"})
        ).status_code == 202
        done = await a.wait(rid, "completed")
        assert "Berlin to Paris" in done["result"]["answer"]
        assert [e["kind"] for e in done["events"]].count("handoff") == 1
        assert (await a.c.post(f"/api/runs/{rid}/reply", json={"text": "again"})).status_code == 409


async def test_peer_failure_is_visible_in_the_run():
    async with api(peer_retries=0) as a:
        r = await a.c.post("/api/agents/flights/chaos", json={"mode": "down"})
        assert r.json()["mode"] == "down"
        rid = (await a.c.post("/api/runs", json={"prompt": FULL})).json()["id"]
        run = await a.wait(rid, "completed")
        assert (
            run["result"]["degraded"]
            and run["result"]["results"]["flights"]["state"] == "unavailable"
        )
        assert any(e["kind"] == "agent.unavailable" for e in run["events"])
        assert (await a.c.post("/api/agents/nope/chaos", json={"mode": "down"})).status_code == 404
        assert (
            await a.c.post("/api/agents/flights/chaos", json={"mode": "bogus"})
        ).status_code == 422


async def test_validation_and_not_found():
    async with api() as a:
        assert (await a.c.post("/api/runs", json={"prompt": "x"})).status_code == 422
        assert (
            await a.c.post("/api/runs", json={"prompt": "valid prompt", "framework": "crewai"})
        ).status_code == 422
        assert (await a.c.get("/api/runs/nope")).status_code == 404
        assert (await a.c.post("/api/runs/nope/reply", json={"text": "x"})).status_code == 404


async def test_sse_stream_replays_then_ends_with_done():
    async with api() as a:
        rid = (await a.c.post("/api/runs", json={"prompt": FULL})).json()["id"]
        kinds = []
        async with a.c.stream("GET", f"/api/runs/{rid}/stream") as r:
            async for line in r.aiter_lines():
                if line.startswith("event:"):
                    kinds.append(line.split(": ")[1])
        assert kinds[-1] == "done" and kinds.count("event") >= 6
        # a late subscriber still gets the whole log
        n = 0
        async with a.c.stream("GET", f"/api/runs/{rid}/stream") as r:
            async for line in r.aiter_lines():
                n += line.startswith("event: event")
        assert n == kinds.count("event")


async def test_api_key_enforced():
    async with swarm_env() as sw:
        s = Settings(openai_api_key=None, api_key="k", agent_urls=sw.registry.s.agent_urls)
        app = create_app(s, registry=sw.registry, store=Store(":memory:"))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://t"
            ) as c:
                assert (await c.get("/api/agents")).status_code == 401
                assert (await c.get("/api/agents", headers={"X-API-Key": "k"})).status_code == 200
                assert (await c.get("/api/health")).status_code == 200


async def test_comparison_report_runs_every_scenario_for_both_frameworks():
    async with swarm_env(peer_retries=0) as sw:
        s = sw.registry.s
        sups = {"langgraph": LangGraphSupervisor(s), "pydanticai": PydanticAISupervisor(s)}
        report = await run_comparison(sw.registry, sups, "offline")
        assert [r["scenario"] for r in report["scenarios"]] == [x.id for x in SCENARIOS]
        for name in sups:
            failed = [
                (r["scenario"], [k for k, v in r[name]["checks"].items() if not v])
                for r in report["scenarios"]
                if not r[name]["passed"]
            ]
            assert not failed, f"{name}: {failed}"
            assert report["summary"][name]["passed"] == len(SCENARIOS)
        assert report["code_lines"]["langgraph"] > 0 and report["code_lines"]["pydanticai"] > 0
        md = to_markdown(report)
        assert "| scenarios passed |" in md and "## langgraph" in md and "## pydanticai" in md
        assert all(p.failures == 0 for p in sw.registry.peers.values())  # chaos was cleaned up


async def test_compare_endpoint():
    async with api(peer_retries=0) as a:
        assert (await a.c.get("/api/compare")).json()["report"] is None
        assert (await a.c.post("/api/compare/run")).status_code == 202
        for _ in range(200):
            st = (await a.c.get("/api/compare")).json()
            if not st["running"] and st["report"]:
                break
            await asyncio.sleep(0.1)
        assert (
            st["report"]["summary"]["langgraph"]["total"] == len(SCENARIOS) and st["error"] is None
        )
