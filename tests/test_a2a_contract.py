"""Contract tests for the A2A server and client, against an echo agent."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from swarm.a2a import models as m
from swarm.a2a.client import A2AClient, A2AError, PeerUnavailable, task_text
from swarm.a2a.server import Reply, TaskContext, build_a2a_app


class Echo:
    async def run(self, message: m.Message, ctx: TaskContext) -> Reply:
        t = message.text
        if t == "slow":
            await ctx.progress("thinking")
            await asyncio.sleep(30)
        if t == "boom":
            raise RuntimeError("kaput")
        if t == "ask":
            return Reply("Which city?", state="input-required")
        if ctx.history and len(ctx.history) > 1 and ctx.history[0].text == "ask":
            return Reply(f"city is {t}")
        await ctx.progress("working on it")
        return Reply(f"echo: {t}", data={"n": len(t)})


CARD = m.AgentCard(
    name="echo",
    description="Echoes",
    url="http://echo",
    skills=[m.Skill(id="echo", name="Echo", description="Echo text", tags=["test"])],
)


@pytest.fixture
def client():
    app, _ = build_a2a_app(CARD, Echo())
    return A2AClient("http://echo", transport=httpx.ASGITransport(app=app))


async def test_agent_card_is_valid_and_served_at_both_well_known_paths(client):
    card = await client.card()
    assert card.name == "echo" and card.protocol_version == "0.3.0" and card.skills[0].id == "echo"
    assert card.capabilities.streaming is True
    raw = (await client.http.get("/.well-known/agent.json")).json()
    assert raw["protocolVersion"] == "0.3.0" and "skills" in raw  # camelCase on the wire
    assert "protocol_version" not in raw


async def test_send_returns_a_completed_task_with_artifact(client):
    t = await client.send("hi")
    assert t.status.state == "completed" and task_text(t) == "echo: hi"
    assert t.artifacts[0].parts[0].text == "echo: hi"
    assert t.status.message.data == {"n": 2}
    assert [x.role for x in t.history] == ["user", "agent"]
    assert t.context_id and t.id


async def test_get_task_and_history_length(client):
    t = await client.send("hello")
    got = await client.get_task(t.id)
    assert got.status.state == "completed" and len(got.history) == 2
    raw = await client._rpc("tasks/get", {"id": t.id, "historyLength": 1})
    assert len(raw["history"]) == 1


async def test_unknown_task_is_task_not_found(client):
    with pytest.raises(A2AError) as e:
        await client.get_task("nope")
    assert e.value.code == m.TASK_NOT_FOUND


async def test_jsonrpc_errors(client):
    post = lambda body: client.http.post("/", json=body)  # noqa: E731
    r = (await post({"jsonrpc": "2.0", "id": 1, "method": "nope"})).json()
    assert r["error"]["code"] == m.METHOD_NOT_FOUND and r["id"] == 1
    r = (await post({"id": 2, "method": "message/send"})).json()
    assert r["error"]["code"] == m.INVALID_REQUEST
    r = (
        await post(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "message/send",
                "params": {"message": {"parts": []}},
            }
        )
    ).json()
    assert r["error"]["code"] == m.INVALID_PARAMS
    r = (
        await client.http.post(
            "/", content=b"{not json", headers={"content-type": "application/json"}
        )
    ).json()
    assert r["error"]["code"] == m.PARSE_ERROR


async def test_failing_handler_is_a_failed_task_not_a_500(client):
    t = await client.send("boom")
    assert t.status.state == "failed" and "kaput" in task_text(t)
    assert (await client.card()).name == "echo"  # the server is still fine


async def test_input_required_then_continue_the_same_task(client):
    t = await client.send("ask")
    assert t.status.state == "input-required" and task_text(t) == "Which city?"
    t2 = await client.send("Paris", task_id=t.id, context_id=t.context_id)
    assert t2.id == t.id and t2.status.state == "completed" and task_text(t2) == "city is Paris"
    with pytest.raises(A2AError) as e:  # a finished task cannot take more input
        await client.send("again", task_id=t.id)
    assert e.value.code == m.INVALID_PARAMS


async def test_non_blocking_send_then_poll_and_cancel(client):
    t = await client.send("slow", blocking=False)
    assert t.status.state in ("submitted", "working")
    await asyncio.sleep(0.05)
    assert (await client.get_task(t.id)).status.state == "working"
    c = await client.cancel(t.id)
    assert c.status.state == "canceled"
    with pytest.raises(A2AError) as e:
        await client.cancel(t.id)
    assert e.value.code == m.TASK_NOT_CANCELABLE


async def test_stream_emits_task_then_status_and_artifact_events_then_final(client):
    events = [e async for e in client.stream("hi")]
    kinds = [e["kind"] for e in events]
    assert kinds[0] == "task"
    assert (
        kinds[-1] == "status-update"
        and events[-1]["final"] is True
        and events[-1]["status"]["state"] == "completed"
    )
    assert "artifact-update" in kinds
    msgs = [
        e["status"]["message"]["parts"][0]["text"]
        for e in events
        if e["kind"] == "status-update" and e["status"].get("message")
    ]
    assert "working on it" in msgs


async def test_stream_rejects_invalid_params_before_streaming(client):
    r = await client.http.post(
        "/",
        json={
            "jsonrpc": "2.0",
            "id": 9,
            "method": "message/stream",
            "params": {"message": {"parts": []}},
        },
    )
    assert "text/event-stream" not in r.headers["content-type"]
    assert r.json()["error"]["code"] == m.INVALID_PARAMS and r.json()["id"] == 9


async def test_unreachable_peer_raises_peer_unavailable():
    c = A2AClient("http://127.0.0.1:1", timeout=0.5)
    with pytest.raises(PeerUnavailable):
        await c.card()
    with pytest.raises(PeerUnavailable):
        await c.send("x")
