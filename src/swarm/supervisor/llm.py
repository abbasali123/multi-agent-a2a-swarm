"""Supervisor-side models: OpenAI when configured, otherwise a rule-based stand-in. Usage is counted either way."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import ValidationError

from swarm.agents.llm import content_text
from swarm.briefs import parse_brief
from swarm.config import Settings
from swarm.models import Brief
from swarm.supervisor.common import Usage

PARSE_SYS = (
    "[task:parse] Extract a trip brief from the user's request. Return JSON with keys: origin (city or null), destination (city or null), "
    "depart_date (YYYY-MM-DD or null), month (lowercase month name or null), nights (integer, default 3), budget (number or null), "
    "currency (ISO code, default USD), interests (subset of art, food, history, outdoors, nightlife), travelers (integer, default 1). "
    "Use null for anything the user did not say; never invent a city."
)
INTRO_SYS = (
    "[task:intro] You are a travel supervisor. Given what specialist agents found, write a 1-2 sentence overview of the plan. "
    "Do not mention prices, dates, hotel names or whether it fits a budget; do not invent anything the agents did not report."
)
OFFLINE_INTRO = "Here is a plan assembled from what each specialist agent found."


class RuleSupervisorModel(BaseChatModel):
    @property
    def _llm_type(self) -> str:
        return "rule-supervisor"

    def bind_tools(self, tools: Any, **kwargs: Any) -> RuleSupervisorModel:  # noqa: ARG002
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:  # noqa: ARG002
        system = next(
            (content_text(m.content) for m in messages if isinstance(m, SystemMessage)), ""
        )
        human = "\n".join(content_text(m.content) for m in messages if isinstance(m, HumanMessage))
        out = (
            json.dumps(parse_brief(human).model_dump())
            if "[task:parse]" in system
            else OFFLINE_INTRO
        )
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=out))])


class UsageCallback(AsyncCallbackHandler):
    def __init__(self, usage: Usage):
        self.usage = usage

    async def on_chat_model_start(self, *args: Any, **kwargs: Any) -> None:
        self.usage.llm_calls += 1

    async def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for gens in response.generations:
            for g in gens:
                um = getattr(getattr(g, "message", None), "usage_metadata", None)
                if um:
                    self.usage.input_tokens += um.get("input_tokens", 0)
                    self.usage.output_tokens += um.get("output_tokens", 0)


def get_supervisor_model(settings: Settings) -> BaseChatModel:
    if settings.use_real_llm:
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.llm_model,
            temperature=0,
            api_key=settings.openai_api_key.get_secret_value(),
            timeout=40,
            max_retries=1,
        )  # type: ignore[union-attr,arg-type]
    return RuleSupervisorModel()


async def parse_with_model(llm: BaseChatModel, prompt: str, usage: Usage) -> Brief:
    """Structured extraction by the model, with the rule-based parser as a safety net for anything it misses or gets wrong."""
    rules = parse_brief(prompt)
    runner = (
        llm
        if isinstance(llm, RuleSupervisorModel)
        else llm.bind(response_format={"type": "json_object"})
    )
    try:
        out = await runner.ainvoke(
            [SystemMessage(content=PARSE_SYS), HumanMessage(content=prompt)],
            config={"callbacks": [UsageCallback(usage)]},
        )
        text = re.sub(
            r"^```(?:json)?|```$", "", content_text(out.content).strip(), flags=re.M
        ).strip()
        brief = Brief.model_validate_json(text)
    except (ValidationError, ValueError, TypeError):
        return rules
    for field in (
        "origin",
        "destination",
        "month",
        "depart_date",
        "budget",
    ):  # fill gaps, never override the model with guesses
        if getattr(brief, field) in (None, "") and getattr(rules, field):
            setattr(brief, field, getattr(rules, field))
    return brief
