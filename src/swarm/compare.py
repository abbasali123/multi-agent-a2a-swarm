"""Run the same scenarios through both supervisors and report what differs: correctness, speed, model usage, code size."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from swarm.supervisor.common import RunCtx, Supervisor
from swarm.supervisor.registry import Registry

PRICE_IN, PRICE_OUT = 0.15 / 1e6, 0.60 / 1e6  # gpt-4o-mini, USD per token
FULL = "Plan a 4 night trip from London to Paris in March for 2 people, budget $3000. We love art and food."


@dataclass
class Scenario:
    id: str
    title: str
    prompt: str
    expect_agents: set[str]
    expect_state: str = "completed"
    contains: list[str] = field(default_factory=list)
    chaos: dict[str, tuple[str, float]] = field(default_factory=dict)
    reply: str | None = None
    timeout_s: float | None = None
    degraded: bool = False


SCENARIOS = [
    Scenario(
        "full-trip",
        "Full trip, all agents",
        FULL,
        {"flights", "hotels", "activities", "currency"},
        contains=["## Flights", "## Where to stay", "## Budget check"],
    ),
    Scenario(
        "single-agent",
        "One agent is enough",
        "Find hotels in Lisbon for 4 nights under $150",
        {"hotels"},
        contains=["## Where to stay"],
    ),
    Scenario(
        "currency",
        "Currency question",
        "How many dollars is 2500 euros? Please convert it.",
        {"currency"},
        contains=["## Money"],
    ),
    Scenario(
        "handoff",
        "Agent asks a question, user answers",
        "Plan a 3 night trip to Paris, we like history",
        {"flights", "hotels", "activities"},
        expect_state="input-required",
        reply="Berlin",
        contains=["Berlin to Paris"],
    ),
    Scenario(
        "peer-down",
        "Flights agent is down",
        FULL,
        {"flights", "hotels", "activities", "currency"},
        chaos={"flights": ("down", 0)},
        degraded=True,
        contains=["## Not available", "## Where to stay"],
    ),
    Scenario(
        "slow-peer",
        "Hotels agent is too slow",
        FULL,
        {"flights", "hotels", "activities", "currency"},
        chaos={"hotels": ("slow", 5.0)},
        timeout_s=1.5,
        degraded=True,
        contains=["timed out", "## Flights"],
    ),
    Scenario(
        "no-match",
        "Nothing can help",
        "What is the meaning of life?",
        set(),
        contains=["could not tell which"],
    ),
]

NOTES = {
    "langgraph": [
        "Fixed pipeline as a state graph (parse, discover, select, delegate, synthesize). Every step is visible and testable on its own.",
        "Which agents run is decided by tool search and rules, so it is repeatable; the model only parses the request and writes the overview.",
        "Adding a step (for example an approval) is adding a node and an edge.",
    ],
    "pydanticai": [
        "The model drives: it sees the top-ranked agent skills and decides what to call with tool calls that PydanticAI runs concurrently.",
        "Less code: no graph to declare, validated structured output comes with the framework, tools are plain functions.",
        "Control flow lives in the model's choices, so behaviour varies with the model; the guardrails are the allow-list of agents and the shared delegation code.",
    ],
}


def _loc(path: str) -> int:
    return sum(
        1
        for line in Path(path).read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    )


def code_size() -> dict[str, int]:
    base = Path(__file__).parent / "supervisor"
    return {
        "langgraph": _loc(str(base / "lg.py")),
        "pydanticai": _loc(str(base / "pai.py")),
        "shared": _loc(str(base / "common.py"))
        + _loc(str(base / "toolsearch.py"))
        + _loc(str(base / "registry.py")),
    }


def reset(registry: Registry) -> None:
    for p in registry.peers.values():
        p.failures, p.opened_at = 0, None


async def run_scenario(sc: Scenario, sup: Supervisor, registry: Registry) -> dict[str, Any]:
    reset(registry)
    saved_timeout = registry.s.peer_timeout_s
    for agent, (mode, delay) in sc.chaos.items():
        await registry.set_chaos(agent, mode, delay)
    if sc.timeout_s:
        registry.s.peer_timeout_s = sc.timeout_s
    events: list[str] = []

    async def emit(
        kind: str, message: str, agent: str | None = None, data: dict[str, Any] | None = None
    ) -> None:
        events.append(kind)

    ctx = RunCtx(registry, emit)
    t0 = time.perf_counter()
    try:
        res = await sup.run(sc.prompt, ctx)  # type: ignore[attr-defined]
        if sc.reply and res.pending_question:
            res = await sup.reply(res, sc.prompt, sc.reply, ctx)  # type: ignore[attr-defined]
        wall = time.perf_counter() - t0
        final_state = "input-required" if res.pending_question else "completed"
        called = {a for a, r in res.results.items() if r.state != "pending"}
        checks = {
            "state": (final_state == "completed") if sc.reply else final_state == sc.expect_state,
            "agents": called == sc.expect_agents,
            "degraded": res.degraded == sc.degraded,
            **{
                f"contains {c!r}": c in res.answer
                or any(c in (r.error or "") for r in res.results.values())
                for c in sc.contains
            },
        }
        out = {"error": None, "state": final_state, "agents": sorted(called), "degraded": res.degraded, "llm_calls": res.llm_calls,
               "input_tokens": res.input_tokens, "output_tokens": res.output_tokens, "answer_chars": len(res.answer)}  # fmt: skip
    except Exception as e:
        wall, checks = time.perf_counter() - t0, {"no crash": False}
        out = {
            "error": f"{type(e).__name__}: {e}",
            "state": "crashed",
            "agents": [],
            "degraded": False,
            "llm_calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "answer_chars": 0,
        }
    finally:
        for agent in sc.chaos:
            await registry.set_chaos(agent, "none")
        registry.s.peer_timeout_s = saved_timeout
    return {**out, "wall_s": round(wall, 3), "checks": checks, "passed": all(checks.values())}


async def run_comparison(
    registry: Registry,
    supervisors: dict[str, Supervisor],
    mode: str,
    scenarios: list[Scenario] | None = None,
) -> dict[str, Any]:
    await registry.refresh()
    rows = []
    for sc in scenarios or SCENARIOS:
        if (
            mode == "openai" and sc.timeout_s
        ):  # real model calls take seconds: give healthy peers room, make the slow one slower still
            sc = replace(sc, timeout_s=15.0, chaos={a: (m, 40.0) for a, (m, _) in sc.chaos.items()})
        rows.append(
            {
                "scenario": sc.id,
                "title": sc.title,
                "prompt": sc.prompt,
                **{
                    name: await run_scenario(sc, sup, registry) for name, sup in supervisors.items()
                },
            }
        )
    summary = {}
    for name in supervisors:
        rs = [r[name] for r in rows]
        tin, tout = sum(r["input_tokens"] for r in rs), sum(r["output_tokens"] for r in rs)
        summary[name] = {
            "passed": sum(r["passed"] for r in rs), "total": len(rs), "avg_wall_s": round(sum(r["wall_s"] for r in rs) / len(rs), 3),
            "llm_calls": sum(r["llm_calls"] for r in rs), "input_tokens": tin, "output_tokens": tout, "cost_usd": round(tin * PRICE_IN + tout * PRICE_OUT, 5),
        }  # fmt: skip
    return {
        "mode": mode,
        "scenarios": rows,
        "summary": summary,
        "code_lines": code_size(),
        "notes": NOTES,
    }


def to_markdown(report: dict[str, Any]) -> str:
    names = list(report["summary"])
    out = [
        f"# Supervisor comparison ({report['mode']})",
        "",
        "| | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for label, key in [
        ("scenarios passed", "passed"),
        ("avg wall time (s)", "avg_wall_s"),
        ("model calls", "llm_calls"),
        ("input tokens", "input_tokens"),
        ("output tokens", "output_tokens"),
        ("cost (USD)", "cost_usd"),
    ]:
        out.append(
            f"| {label} | "
            + " | ".join(
                str(report["summary"][n][key])
                + (f"/{report['summary'][n]['total']}" if key == "passed" else "")
                for n in names
            )
            + " |"
        )
    out.append(
        "| supervisor code (lines) | "
        + " | ".join(str(report["code_lines"][n]) for n in names)
        + " |"
    )
    out += [
        "",
        "## Scenarios",
        "",
        "| scenario | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for r in report["scenarios"]:
        out.append(
            f"| {r['title']} | "
            + " | ".join(
                ("pass" if r[n]["passed"] else "FAIL")
                + f" ({r[n]['wall_s']}s, {r[n]['llm_calls']} calls)"
                for n in names
            )
            + " |"
        )
    for n in names:
        out += ["", f"## {n}", *[f"- {x}" for x in report["notes"][n]]]
    return "\n".join(out)
