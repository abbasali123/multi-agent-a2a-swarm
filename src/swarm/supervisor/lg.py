"""Supervisor 1 of 2: LangGraph. A fixed pipeline as a state graph: parse, discover, select, delegate, synthesize."""

from __future__ import annotations

from typing import Any, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from swarm.config import Settings
from swarm.models import AgentResult, Brief, RunResult
from swarm.supervisor.common import (
    RunCtx,
    assemble,
    continue_after_input,
    delegate_all,
    finish,
    pending_question,
)
from swarm.supervisor.llm import INTRO_SYS, UsageCallback, get_supervisor_model, parse_with_model
from swarm.supervisor.toolsearch import Selection, select_agents


class State(TypedDict, total=False):
    prompt: str
    brief: Brief
    selected: list[Selection]
    results: dict[str, AgentResult]
    answer: str


class LangGraphSupervisor:
    name = "langgraph"

    def __init__(self, settings: Settings, llm: BaseChatModel | None = None):
        self.s = settings
        self.llm = llm or get_supervisor_model(settings)

    async def intro(
        self, prompt: str, brief: Brief, results: dict[str, AgentResult], ctx: RunCtx
    ) -> str | None:
        body = "\n".join(f"{r.agent}: {r.text}" for r in results.values() if r.state == "completed")
        out = await self.llm.ainvoke(
            [SystemMessage(content=INTRO_SYS), HumanMessage(content=f"Request: {prompt}\n\nAgent findings:\n{body}")], config={"callbacks": [UsageCallback(ctx.usage)]}
        )  # fmt: skip
        return str(out.content).strip() or None

    def _graph(self, ctx: RunCtx):
        async def parse(st: State) -> dict[str, Any]:
            brief = await parse_with_model(self.llm, st["prompt"], ctx.usage)
            await ctx.emit(
                "brief", "Understood the request", None, brief.model_dump(exclude_defaults=True)
            )
            return {"brief": brief}

        async def discover(st: State) -> dict[str, Any]:
            await ctx.registry.refresh()
            cat = ctx.registry.catalog()
            await ctx.emit(
                "discover",
                f"Discovered {len({a for a, _ in cat})} agents with {len(cat)} skills via their A2A agent cards",
                None,
                None,
            )
            return {}

        async def select(st: State) -> dict[str, Any]:
            sel = select_agents(
                st["prompt"], st["brief"], ctx.registry.catalog(), limit=self.s.max_agents_per_run
            )
            await ctx.emit(
                "select",
                "Tool search picked: "
                + (", ".join(f"{s.agent} ({s.reason})" for s in sel) or "no agent"),
                None,
                {"selected": [s.__dict__ for s in sel]},
            )
            return {"selected": sel}

        async def delegate(st: State) -> dict[str, Any]:
            if not st["selected"]:
                return {"results": {}}
            return {"results": await delegate_all(ctx, st["selected"], st["prompt"], st["brief"])}

        def after_delegate(st: State) -> str:
            return "end" if pending_question(st["results"]) or not st["results"] else "synthesize"

        async def synthesize(st: State) -> dict[str, Any]:
            await ctx.emit("synthesize", "Writing the plan", None, None)
            return {
                "answer": assemble(
                    st["brief"],
                    st["results"],
                    await self.intro(st["prompt"], st["brief"], st["results"], ctx),
                )
            }

        g = StateGraph(State)
        for n, f in [
            ("parse", parse),
            ("discover", discover),
            ("select", select),
            ("delegate", delegate),
            ("synthesize", synthesize),
        ]:
            g.add_node(n, f)
        g.add_edge(START, "parse")
        g.add_edge("parse", "discover")
        g.add_edge("discover", "select")
        g.add_edge("select", "delegate")
        g.add_conditional_edges(
            "delegate", after_delegate, {"end": END, "synthesize": "synthesize"}
        )
        g.add_edge("synthesize", END)
        return g.compile()

    async def run(self, prompt: str, ctx: RunCtx) -> RunResult:
        out = await self._graph(ctx).ainvoke({"prompt": prompt})
        if not out.get("selected"):
            return finish(
                prompt,
                out["brief"],
                [],
                {},
                "I could not tell which of my agents can help with that. Try mentioning a destination.",
                ctx,
            )
        return finish(
            prompt, out["brief"], out["selected"], out["results"], out.get("answer", ""), ctx
        )

    async def reply(self, prior: RunResult, prompt: str, text: str, ctx: RunCtx) -> RunResult:
        async def intro(p: str, b: Brief, r: dict[str, AgentResult]) -> str | None:
            return await self.intro(p, b, r, ctx)

        return await continue_after_input(prior, prompt, text, ctx, intro)
