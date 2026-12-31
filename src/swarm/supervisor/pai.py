"""Supervisor 2 of 2: PydanticAI. The model drives: it sees only the top-ranked agent skills and decides which
agents to call by emitting tool calls, which PydanticAI runs concurrently."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from pydantic_ai import Agent, RunContext
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel

from swarm.briefs import parse_brief
from swarm.config import Settings
from swarm.models import AgentResult, Brief, RunResult
from swarm.supervisor.common import (
    RunCtx,
    assemble,
    call_agent,
    continue_after_input,
    finish,
    pending_question,
)
from swarm.supervisor.llm import OFFLINE_INTRO
from swarm.supervisor.toolsearch import Selection, rank, select_agents

SYSTEM = (
    "You are a travel supervisor. You cannot answer travel questions yourself; you delegate to specialist agents with the ask_agent tool. "
    "Call every agent you need in one step so they run in parallel. Then write a 1-2 sentence overview of the plan. "
    "Do not mention prices, dates, hotel names or whether it fits a budget; do not invent anything the agents did not report.\n"
    "Agents you may call (the most relevant ones for this request):\n{catalog}"
)


@dataclass
class Deps:
    ctx: RunCtx
    prompt: str
    brief: Brief
    results: dict[str, AgentResult] = field(default_factory=dict)


def _offline_model(selection: list[Selection], brief: Brief) -> FunctionModel:
    """Deterministic stand-in with the same shape as the real thing: ask for the agents in one step, then conclude."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.output_tools:  # structured-output request: the brief
            return ModelResponse(
                parts=[ToolCallPart(info.output_tools[0].tool_name, brief.model_dump())]
            )
        returned = any(
            isinstance(p, ToolReturnPart) for m in messages for p in getattr(m, "parts", [])
        )
        if not returned and selection:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "ask_agent", {"agent": s.agent, "request": "plan this part of the trip"}
                    )
                    for s in selection
                ]
            )
        return ModelResponse(parts=[TextPart(OFFLINE_INTRO)])

    return FunctionModel(fn)


class PydanticAISupervisor:
    name = "pydanticai"

    def __init__(self, settings: Settings, model: Model | None = None):
        self.s, self._model = settings, model

    def _model_for(self, selection: list[Selection], brief: Brief) -> Model | str:
        if self._model is not None:
            return self._model
        if self.s.use_real_llm:
            from pydantic_ai.models.openai import OpenAIChatModel
            from pydantic_ai.providers.openai import OpenAIProvider

            return OpenAIChatModel(
                self.s.llm_model,
                provider=OpenAIProvider(api_key=self.s.openai_api_key.get_secret_value()),
            )  # type: ignore[union-attr]
        return _offline_model(selection, brief)

    @staticmethod
    def _count(ctx: RunCtx, usage) -> None:
        ctx.usage.llm_calls += usage.requests
        ctx.usage.input_tokens += usage.input_tokens or 0
        ctx.usage.output_tokens += usage.output_tokens or 0

    async def _parse(self, prompt: str, ctx: RunCtx) -> Brief:
        rules = parse_brief(prompt)
        model = self._model_for([], rules)
        agent = Agent(
            model,
            output_type=Brief,
            system_prompt="Extract the trip brief. Use null for anything not stated; never invent a city.",
        )
        try:
            res = await agent.run(prompt)
        except Exception:
            return rules
        self._count(ctx, res.usage)
        brief = res.output
        for f in ("origin", "destination", "month", "depart_date", "budget"):
            if getattr(brief, f) in (None, "") and getattr(rules, f):
                setattr(brief, f, getattr(rules, f))
        return brief

    async def run(self, prompt: str, ctx: RunCtx) -> RunResult:
        brief = await self._parse(prompt, ctx)
        await ctx.emit(
            "brief", "Understood the request", None, brief.model_dump(exclude_defaults=True)
        )
        await ctx.registry.refresh()
        catalog = ctx.registry.catalog()
        await ctx.emit(
            "discover",
            f"Discovered {len({a for a, _ in catalog})} agents with {len(catalog)} skills via their A2A agent cards",
            None,
            None,
        )
        selection = select_agents(prompt, brief, catalog, limit=self.s.max_agents_per_run)
        top = [a for a, sc, _ in rank(prompt, catalog) if a in {s.agent for s in selection}]
        # Tool search: the model is only told about the agents that matter for this request.
        shown = "\n".join(f"- {a}: {sk.description}" for a, sk in catalog if a in top) or "(none)"
        await ctx.emit(
            "select",
            f"Tool search offered the model {len(top)} of {len({a for a, _ in catalog})} agents",
            None,
            {"selected": [s.__dict__ for s in selection]},
        )

        deps = Deps(ctx, prompt, brief)
        agent: Agent[Deps, str] = Agent(
            self._model_for(selection, brief),
            deps_type=Deps,
            system_prompt=SYSTEM.format(catalog=shown),
        )
        allowed = set(top)

        @agent.tool
        async def ask_agent(rc: RunContext[Deps], agent: str, request: str) -> str:  # noqa: ARG001
            """Delegate part of the trip to a specialist agent by name and get its answer."""
            if agent not in allowed:
                return f"Unknown agent {agent!r}. Available: {sorted(allowed)}"
            res = await call_agent(rc.deps.ctx, agent, rc.deps.prompt, rc.deps.brief)
            rc.deps.results[agent] = res
            return (
                res.text if res.state == "completed" else f"[{res.state}] {res.error or res.text}"
            )

        try:
            out = await agent.run(
                f"{prompt}\n\nStructured brief: {json.dumps(brief.model_dump(exclude_defaults=True))}",
                deps=deps,
            )
        except Exception as e:  # the model loop failed after peers may already have answered
            await ctx.emit("error", f"Model loop failed: {type(e).__name__}", None, None)
            intro, results = None, deps.results
        else:
            self._count(ctx, out.usage)
            intro, results = out.output, deps.results
        if not selection and not results:
            return finish(
                prompt,
                brief,
                [],
                {},
                "I could not tell which of my agents can help with that. Try mentioning a destination.",
                ctx,
            )
        if pending_question(results):
            return finish(prompt, brief, selection, results, "", ctx)
        await ctx.emit("synthesize", "Writing the plan", None, None)
        return finish(prompt, brief, selection, results, assemble(brief, results, intro), ctx)

    async def reply(self, prior: RunResult, prompt: str, text: str, ctx: RunCtx) -> RunResult:
        async def intro(p: str, b: Brief, r: dict[str, AgentResult]) -> str | None:  # noqa: ARG001
            return OFFLINE_INTRO if not self.s.use_real_llm else None

        return await continue_after_input(prior, prompt, text, ctx, intro)
