from __future__ import annotations

import time

import pytest
from conftest import swarm_env

from swarm.a2a.client import A2AClient
from swarm.briefs import parse_brief
from swarm.config import Settings
from swarm.supervisor.lg import LangGraphSupervisor
from swarm.supervisor.pai import PydanticAISupervisor
from swarm.supervisor.registry import Peer
from swarm.supervisor.toolsearch import select_agents

FULL = "Plan a 4 night trip from London to Paris in March for 2 people, budget $3000. We love art and food."
IMPLS = [LangGraphSupervisor, PydanticAISupervisor]


def impl(cls):
    return cls(Settings(openai_api_key=None))


async def test_registry_discovers_cards_and_skills():
    async with swarm_env() as sw:
        names = {a for a, _ in sw.registry.catalog()}
        assert names == {"flights", "hotels", "activities", "currency"}
        status = {s["name"]: s for s in sw.registry.status()}
        assert all(s["up"] and s["breaker"] == "closed" for s in status.values())


async def test_registry_survives_a_peer_that_is_not_there():
    async with swarm_env() as sw:
        sw.registry.peers["http://ghost"] = Peer(
            "http://ghost", A2AClient("http://ghost", timeout=0.3)
        )
        await sw.registry.refresh()
        ghost = next(s for s in sw.registry.status() if s["url"] == "http://ghost")
        assert not ghost["up"] and ghost["error"]
        assert len(sw.registry.catalog()) == 4  # the real agents are still there


def test_tool_search_selects_by_skill_not_by_everything():
    from swarm.agents.specs import SPECS

    catalog = [(a, sk) for a, sp in SPECS.items() for sk in sp.skills]
    pick = lambda p: [s.agent for s in select_agents(p, parse_brief(p), catalog)]  # noqa: E731
    assert pick("Find hotels in Lisbon for 4 nights") == ["hotels"]
    assert pick("Convert 2500 EUR to USD") == ["currency"]
    assert set(pick(FULL)) == {
        "flights",
        "hotels",
        "activities",
        "currency",
    }  # USD budget, euro destination
    assert "currency" in pick(
        "Plan a trip to Tokyo for a week, budget $4000"
    )  # USD budget, yen destination
    assert pick("what is the meaning of life") == []


@pytest.mark.parametrize("cls", IMPLS)
async def test_full_trip_end_to_end(cls):
    async with swarm_env() as sw:
        res = await impl(cls).run(FULL, sw.ctx())
        assert not res.degraded and res.pending_question is None
        assert set(res.selected) >= {"flights", "hotels", "activities"}
        assert all(r.state == "completed" for r in res.results.values())
        a = res.answer
        assert a.startswith("# London → Paris, 4 nights")
        assert (
            "## Flights" in a
            and "## Where to stay" in a
            and "## What to do" in a
            and "## Budget check" in a
        )
        assert "within budget" in a or "over budget" in a
        kinds = [k for k, _, _ in sw.events]
        assert kinds[:3] == ["brief", "discover", "select"] and "synthesize" in kinds
        assert res.llm_calls >= 2


@pytest.mark.parametrize("cls", IMPLS)
async def test_only_the_agents_that_are_needed_are_called(cls):
    async with swarm_env() as sw:
        res = await impl(cls).run("Find hotels in Lisbon for 4 nights", sw.ctx())
        assert res.selected == ["hotels"] and list(res.results) == ["hotels"]
        assert sw.apps["flights"][1].tasks == {} and sw.apps["activities"][1].tasks == {}


@pytest.mark.parametrize("cls", IMPLS)
async def test_agents_run_in_parallel(cls):
    async with swarm_env() as sw:
        for a in ("flights", "hotels", "activities"):
            sw.chaos(a, "slow", 0.4)
        t0 = time.perf_counter()
        res = await impl(cls).run(FULL, sw.ctx())
        took = time.perf_counter() - t0
        assert all(r.state == "completed" for r in res.results.values())
        assert took < 0.4 * 3 * 0.8, f"agents ran one after another ({took:.2f}s)"


@pytest.mark.parametrize("cls", IMPLS)
async def test_handoff_when_an_agent_needs_input(cls):
    async with swarm_env() as sw:
        sup = impl(cls)
        first = await sup.run("Plan a 3 night trip to Paris, we like history", sw.ctx())
        assert first.pending_question == {
            "agent": "flights",
            "question": "Which city are you flying from?",
        }
        assert first.answer == "" and first.results["hotels"].state == "completed"
        task = first.results["flights"].task_id

        second = await sup.reply(
            first, "Plan a 3 night trip to Paris, we like history", "Berlin", sw.ctx()
        )
        assert second.pending_question is None and second.results["flights"].state == "completed"
        assert (
            second.results["flights"].task_id == task
        )  # same A2A task: a handoff, not a new conversation
        assert "Berlin to Paris" in second.answer and "## Flights" in second.answer
        assert any(k == "handoff" for k, _, _ in sw.events)


@pytest.mark.parametrize("cls", IMPLS)
async def test_a_dead_peer_degrades_the_plan_instead_of_failing_it(cls):
    async with swarm_env(peer_retries=1) as sw:
        sw.chaos("flights", "down")
        res = await impl(cls).run(FULL, sw.ctx())
        assert res.degraded
        assert (
            res.results["flights"].state == "unavailable" and res.results["flights"].attempts == 2
        )
        assert res.results["hotels"].state == "completed"
        assert (
            "## Not available" in res.answer and "flights agent could not be reached" in res.answer
        )
        assert "## Where to stay" in res.answer and "## Flights" not in res.answer


async def test_circuit_breaker_opens_then_recovers():
    async with swarm_env(peer_retries=0, breaker_threshold=2, breaker_cooldown_s=0.3) as sw:
        sw.chaos("flights", "down")
        sup = impl(LangGraphSupervisor)
        for _ in range(2):
            await sup.run("Flights from London to Paris", sw.ctx())
        peer = sw.registry.by_name("flights")
        assert sw.registry.breaker_state(peer) == "open"
        sw.events.clear()
        res = await sup.run("Flights from London to Paris", sw.ctx())
        assert (
            "circuit open" in res.results["flights"].error and res.results["flights"].attempts == 0
        )  # not even tried
        sw.chaos("flights", "none")
        import asyncio

        await asyncio.sleep(0.35)
        assert sw.registry.breaker_state(peer) == "half-open"
        ok = await sup.run("Flights from London to Paris", sw.ctx())
        assert (
            ok.results["flights"].state == "completed"
            and sw.registry.breaker_state(peer) == "closed"
        )


async def test_a_slow_peer_times_out_and_is_cancelled():
    async with swarm_env(peer_timeout_s=0.3, peer_retries=0) as sw:
        sw.chaos("hotels", "slow", 3)
        t0 = time.perf_counter()
        res = await impl(LangGraphSupervisor).run("Find hotels in Lisbon for 4 nights", sw.ctx())
        assert time.perf_counter() - t0 < 1.5
        assert (
            res.results["hotels"].state == "unavailable"
            and "timed out" in res.results["hotels"].error
        )


async def test_a_failing_task_is_reported_as_failed():
    async with swarm_env(peer_retries=0) as sw:
        sw.chaos("hotels", "error")
        res = await impl(PydanticAISupervisor).run("Find hotels in Lisbon for 4 nights", sw.ctx())
        assert (
            res.results["hotels"].state == "failed"
            and "injected failure" in res.results["hotels"].error
        )
        assert res.degraded


@pytest.mark.parametrize("cls", IMPLS)
async def test_request_no_agent_can_help_with(cls):
    async with swarm_env() as sw:
        res = await impl(cls).run("what is the meaning of life", sw.ctx())
        assert res.selected == [] and "could not tell which" in res.answer
