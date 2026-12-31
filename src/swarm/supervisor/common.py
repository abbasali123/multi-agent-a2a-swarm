"""Pieces both supervisor implementations share, so the comparison is about the framework, not the plumbing:
the run context and events, delegation to peers, the budget estimate and the offline answer writer."""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from swarm.agents.data import RATES_USD
from swarm.models import AgentResult, Brief, RunResult
from swarm.supervisor.registry import Registry
from swarm.supervisor.toolsearch import Selection

Emit = Callable[[str, str, str | None, dict[str, Any] | None], Awaitable[None]]


@dataclass
class Usage:
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class RunCtx:
    registry: Registry
    emit: Emit
    usage: Usage = field(default_factory=Usage)
    started: float = field(default_factory=time.perf_counter)


class Supervisor(Protocol):
    name: str

    async def run(self, prompt: str, ctx: RunCtx) -> RunResult: ...


def request_for(agent: str, prompt: str, brief: Brief) -> str:
    """What we say to each agent: the user's words plus the structured brief travels as a data part."""
    return prompt


async def call_agent(ctx: RunCtx, agent: str, prompt: str, brief: Brief, **kw: Any) -> AgentResult:
    await ctx.emit("agent.start", f"Delegating to {agent}", agent, None)

    async def progress(text: str) -> None:
        await ctx.emit("agent.progress", text, agent, None)

    res = await ctx.registry.call(
        agent, request_for(agent, prompt, brief), brief.model_dump(), on_progress=progress, **kw
    )
    kind = {
        "completed": "agent.done",
        "input-required": "agent.input",
        "failed": "agent.failed",
        "unavailable": "agent.unavailable",
    }.get(res.state, "agent.done")
    msg = {
        "completed": f"{agent} answered in {res.duration_s}s",
        "input-required": f"{agent} needs input: {res.text}",
    }.get(res.state, f"{agent} {res.state}: {res.error}")
    await ctx.emit(
        kind,
        msg,
        agent,
        {"duration_s": res.duration_s, "attempts": res.attempts, "tool_calls": len(res.tool_calls)},
    )
    return res


async def delegate_all(
    ctx: RunCtx, selected: list[Selection], prompt: str, brief: Brief
) -> dict[str, AgentResult]:
    """Fan out to every selected agent at once."""
    results = await asyncio.gather(*(call_agent(ctx, s.agent, prompt, brief) for s in selected))
    return {r.agent: r for r in results}


def pending_question(results: dict[str, AgentResult]) -> dict[str, str] | None:
    for r in results.values():
        if r.state == "input-required":
            return {"agent": r.agent, "question": r.text}
    return None


def _tool_json(r: AgentResult, name: str) -> list[dict[str, Any]]:
    out = []
    for c in r.tool_calls:
        if c.get("name") == name and not c.get("error"):
            with contextlib.suppress(
                ValueError, TypeError, KeyError
            ):  # truncated for the UI means not usable as data
                out.append(json.loads(c["result"]))
    return out


def estimate(results: dict[str, AgentResult], brief: Brief) -> dict[str, Any] | None:
    """Cost of the cheapest flight pair and top hotel, computed from the agents' structured tool results."""
    parts: dict[str, float] = {}
    if (f := results.get("flights")) and f.state == "completed":
        legs = _tool_json(f, "search_flights")
        if len(legs) >= 2:
            parts["flights"] = (
                legs[0]["options"][0]["price_usd"] + legs[1]["options"][0]["price_usd"]
            ) * brief.travelers
    if (h := results.get("hotels")) and h.state == "completed":
        found = _tool_json(h, "search_hotels")
        if found and found[0]["hotels"]:
            parts["hotel"] = found[0]["hotels"][0]["total_usd"] * max(1, -(-brief.travelers // 2))
    if not parts:
        return None
    total = sum(parts.values())
    out: dict[str, Any] = {"parts_usd": parts, "total_usd": round(total, 2)}
    if brief.budget:
        budget_usd = brief.budget / RATES_USD.get(brief.currency, 1.0)
        out |= {
            "budget_usd": round(budget_usd, 2),
            "remaining_usd": round(budget_usd - total, 2),
            "within_budget": total <= budget_usd,
        }
    return out


def budget_section(est: dict[str, Any] | None) -> str:
    if not est:
        return ""
    lines = [f"- {k}: ${v:,.0f}" for k, v in est["parts_usd"].items()]
    lines.append(f"- **estimated total: ${est['total_usd']:,.0f}**")
    if "within_budget" in est:
        verdict = (
            f"within budget, ${est['remaining_usd']:,.0f} to spare"
            if est["within_budget"]
            else f"over budget by ${-est['remaining_usd']:,.0f}"
        )
        lines.append(f"- budget ${est['budget_usd']:,.0f}: {verdict}")
    return "## Budget check\n" + "\n".join(lines)


TITLES = {
    "flights": "Flights",
    "hotels": "Where to stay",
    "activities": "What to do",
    "currency": "Money",
}


def unavailable_notes(results: dict[str, AgentResult]) -> str:
    bad = [r for r in results.values() if r.state in ("failed", "unavailable")]
    if not bad:
        return ""
    return "## Not available\n" + "\n".join(
        f"- The {r.agent} agent could not be reached ({r.error}); this part is missing."
        for r in bad
    )


def assemble(brief: Brief, results: dict[str, AgentResult], intro: str | None = None) -> str:
    """Write the final plan from agent answers. The numbers come from code, never from a model."""
    title = (
        f"# {brief.origin + ' → ' if brief.origin else ''}{brief.destination or 'Your trip'}"
        + (f", {brief.nights} nights" if brief.destination else "")
    )
    out = [title]
    if intro:
        out.append(intro)
    for agent in ("flights", "hotels", "activities", "currency"):
        r = results.get(agent)
        if r and r.state == "completed":
            out.append(f"## {TITLES[agent]}\n{r.text}")
    for block in (budget_section(estimate(results, brief)), unavailable_notes(results)):
        if block:
            out.append(block)
    return "\n\n".join(out)


def finish(
    prompt: str,
    brief: Brief,
    selected: list[Selection],
    results: dict[str, AgentResult],
    answer: str,
    ctx: RunCtx,
) -> RunResult:
    degraded = any(r.state in ("failed", "unavailable") for r in results.values())
    q = pending_question(results)
    return RunResult(
        answer="" if q else answer, brief=brief, selected=[s.agent for s in selected], results=results, degraded=degraded, pending_question=q,
        llm_calls=ctx.usage.llm_calls, input_tokens=ctx.usage.input_tokens, output_tokens=ctx.usage.output_tokens,
    )  # fmt: skip


async def continue_after_input(
    prior: RunResult,
    prompt: str,
    reply: str,
    ctx: RunCtx,
    intro: Callable[[str, Brief, dict[str, AgentResult]], Awaitable[str | None]],
) -> RunResult:
    """Handoff: the user's answer goes straight to the agent that asked, on its existing task, and we then finish the plan."""
    q = prior.pending_question
    if not q:
        raise ValueError("this run is not waiting for input")
    results = dict(prior.results)
    old = results[q["agent"]]
    await ctx.emit(
        "handoff", f"Handing the conversation to {q['agent']}: “{reply}”", q["agent"], None
    )
    results[q["agent"]] = await call_agent(
        ctx, q["agent"], reply, prior.brief, task_id=old.task_id, context_id=old.context_id
    )
    selected = [Selection(a, 0, "") for a in prior.selected]
    if pending_question(results):
        return finish(prompt, prior.brief, selected, results, "", ctx)
    await ctx.emit("synthesize", "Writing the plan", None, None)
    return finish(
        prompt,
        prior.brief,
        selected,
        results,
        assemble(prior.brief, results, await intro(prompt, prior.brief, results)),
        ctx,
    )
