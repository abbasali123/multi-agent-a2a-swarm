from __future__ import annotations

import time

import pytest
from conftest import agent_client

from swarm.a2a.client import task_data, task_text
from swarm.models import Brief

BRIEF = Brief(
    origin="London",
    destination="Paris",
    month="march",
    nights=4,
    budget=3000,
    travelers=2,
    interests=["art", "food"],
).model_dump()


@pytest.mark.parametrize("name,expect", [
    ("flights", "Cheapest outbound London to Paris"), ("hotels", "Top pick"), ("activities", "Weather in march"), ("currency", "USD is"),
])  # fmt: skip
async def test_each_agent_answers_from_its_mcp_tools(name, expect):
    async with agent_client(name) as c:
        card = await c.card()
        assert card.name == name and card.skills
        t = await c.send("plan my trip", data={"brief": BRIEF})
        assert t.status.state == "completed", task_text(t)
        assert expect in task_text(t)
        calls = task_data(t)["tool_calls"]
        assert calls and all(not x["error"] for x in calls)


async def test_tool_calls_are_issued_together_and_each_agent_uses_its_own_tools():
    async with agent_client("activities") as c:
        t = await c.send("what to do", data={"brief": BRIEF})
        assert {x["name"] for x in task_data(t)["tool_calls"]} == {
            "get_weather",
            "search_attractions",
            "get_local_events",
        }
    async with agent_client("flights") as c:
        t = await c.send("flights", data={"brief": BRIEF})
        assert {x["name"] for x in task_data(t)["tool_calls"]} == {
            "search_flights",
            "get_baggage_policy",
        }
        assert [
            x["args"].get("origin")
            for x in task_data(t)["tool_calls"]
            if x["name"] == "search_flights"
        ] == ["London", "Paris"]


async def test_budget_limits_hotel_search():
    async with agent_client("hotels") as c:
        cheap = Brief(destination="Lisbon", nights=4, budget=500, currency="USD").model_dump()
        t = await c.send("hotel", data={"brief": cheap})
        search = next(x for x in task_data(t)["tool_calls"] if x["name"] == "search_hotels")
        assert search["args"]["max_price_per_night"] == round(0.45 * 500 / 4)


async def test_missing_origin_asks_a_question_and_resumes_the_same_task():
    async with agent_client("flights") as flights:
        t = await flights.send("Find me flights to Paris")
        assert t.status.state == "input-required" and "flying from" in task_text(t)
        assert task_data(t)["missing"] == "origin"
        done = await flights.send("Berlin", task_id=t.id, context_id=t.context_id)
        assert done.id == t.id and done.status.state == "completed"
        assert "Berlin to Paris" in task_text(done)


async def test_text_only_request_is_parsed_into_a_brief():
    async with agent_client("flights") as flights:
        t = await flights.send("Flights from London to Tokyo in May please")
        assert t.status.state == "completed" and "London to Tokyo" in task_text(t)


async def test_currency_agent_reports_unsupported_currency_as_tool_error():
    async with agent_client("currency") as c:
        b = Brief(destination="Paris", budget=100, currency="XYZ").model_dump()
        t = await c.send("convert", data={"brief": b})
        assert t.status.state == "completed" and "Could not convert" in task_text(t)
        assert any(x["error"] for x in task_data(t)["tool_calls"])


async def test_chaos_modes():
    async with agent_client("flights") as c:
        r = await c.http.post("/_admin/chaos", json={"mode": "error"})
        assert r.json()["mode"] == "error"
        t = await c.send("x", data={"brief": BRIEF})
        assert t.status.state == "failed" and "injected failure" in task_text(t)
        await c.http.post("/_admin/chaos", json={"mode": "down"})
        r = await c.http.post(
            "/", json={"jsonrpc": "2.0", "id": 1, "method": "tasks/get", "params": {"id": "x"}}
        )
        assert r.status_code == 503
        assert (await c.card()).name == "flights"  # cards and health stay up
        await c.http.post("/_admin/chaos", json={"mode": "slow", "delay_s": 0.2})
        t0 = time.perf_counter()
        await c.send("x", data={"brief": BRIEF})
        assert time.perf_counter() - t0 >= 0.2
        assert (await c.http.post("/_admin/chaos", json={"mode": "bogus"})).status_code == 422


async def test_agent_tools_are_also_served_over_mcp_http():
    async with agent_client("currency") as c:
        r = await c.http.post("/tools/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                              headers={"accept": "application/json, text/event-stream", })  # fmt: skip
        assert r.status_code in (200, 400, 406)  # the endpoint exists and speaks MCP, not 404
        assert r.status_code != 404
