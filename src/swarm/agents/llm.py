"""Chat models for the agents. With an OpenAI key an agent is driven by gpt-4o-mini. Without one a rule-based
model stands in: it issues the same parallel tool calls and writes the answer from the tool results, so the
MCP, A2A and LangGraph machinery behaves the same either way."""

from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from swarm.config import Settings


def content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    return "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)


def tool_json(msg: ToolMessage) -> dict[str, Any]:
    try:
        return json.loads(content_text(msg.content))
    except (ValueError, TypeError):
        return {"error": content_text(msg.content)}


def _trip(messages: list[BaseMessage]) -> dict[str, Any]:
    for m in messages:
        if isinstance(m, HumanMessage):
            hit = re.search(r"^TRIP: (.*)$", content_text(m.content), re.M)
            if hit:
                return json.loads(hit.group(1))
    return {}


def _calls(*calls: tuple[str, dict[str, Any]]) -> AIMessage:
    return AIMessage(
        content="",
        tool_calls=[
            {"name": n, "args": a, "id": f"call_{i}_{n}"} for i, (n, a) in enumerate(calls)
        ],
    )


def plan(agent: str, t: dict[str, Any]) -> AIMessage:
    """First turn: every independent lookup in one go, so the tool node runs them in parallel."""
    dest, orig, month = t.get("destination") or "", t.get("origin") or "", t.get("month")
    if agent == "flights":
        return _calls(("search_flights", {"origin": orig, "destination": dest, "date": t.get("depart_date")}),
                      ("search_flights", {"origin": dest, "destination": orig, "date": None}),
                      ("get_baggage_policy", {"airline": "any"}))  # fmt: skip
    if agent == "hotels":
        args: dict[str, Any] = {"city": dest, "nights": t.get("nights", 3)}
        if t.get("hotel_budget_per_night"):
            args["max_price_per_night"] = t["hotel_budget_per_night"]
        return _calls(("search_hotels", args), ("get_neighborhoods", {"city": dest}))
    if agent == "activities":
        return _calls(("get_weather", {"city": dest, "month": month}), ("search_attractions", {"city": dest, "interests": t.get("interests") or None}),
                      ("get_local_events", {"city": dest, "month": month}))  # fmt: skip
    if agent == "currency":
        return _calls(("convert", {"amount": t.get("budget") or 0, "from_currency": t.get("currency", "USD"), "to_currency": t.get("target_currency", "USD")}),
                      ("get_rates", {"base": t.get("currency", "USD")}))  # fmt: skip
    return AIMessage(content="I have no tools for that.")


def compose(agent: str, t: dict[str, Any], results: dict[str, list[dict[str, Any]]]) -> str:
    """Second turn: write the answer from what the tools returned."""
    if agent == "flights":
        out, back = results["search_flights"][0], results["search_flights"][1]
        o, r, bag = out["options"][0], back["options"][0], results["get_baggage_policy"][0]
        total = (o["price_usd"] + r["price_usd"]) * t.get("travelers", 1)
        return (f"Cheapest outbound {out['origin']} to {out['destination']}: {o['airline']} {o['flight']} departing {o['depart']}, {o['duration_h']}h, "
                f"{'non-stop' if not o['stops'] else str(o['stops']) + ' stop'}, ${o['price_usd']}. Return: {r['airline']} {r['flight']} ${r['price_usd']}. "
                f"Flights for {t.get('travelers', 1)}: ${total}. Carry-on {bag['carry_on_kg']} kg; checked bag ${bag['checked_bag_fee_usd']}.")  # fmt: skip
    if agent == "hotels":
        res = results["search_hotels"][0]
        if not res["hotels"]:
            return f"No hotels in {res['city']} under the nightly limit."
        h = res["hotels"][0]
        areas = ", ".join(
            f"{a['name']} ({a['vibe']})" for a in results["get_neighborhoods"][0]["areas"]
        )
        return (f"Top pick: {h['name']} in {h['area']}, {h['stars']} stars, rated {h['rating']}, ${h['price_per_night_usd']}/night = ${h['total_usd']} for "
                f"{res['nights']} nights. {len(res['hotels'])} options in total. Areas: {areas}.")  # fmt: skip
    if agent == "activities":
        w, a, e = (
            results["get_weather"][0],
            results["search_attractions"][0],
            results["get_local_events"][0],
        )
        sights = ", ".join(x["name"] for x in a["attractions"][:5])
        return (f"Weather in {w['month']}: {w['avg_low_c']}-{w['avg_high_c']}°C, {w['summary']}, about {w['rain_days']} rain days. "
                f"For {', '.join(a['matched_interests'])}: {sights}. Events: {'; '.join(x['name'] + ' (' + x['when'] + ')' for x in e['events'])}.")  # fmt: skip
    if agent == "currency":
        c, r = results["convert"][0], results["get_rates"][0]
        if "error" in c:
            return f"Could not convert: {c['error']}"
        eur = r["rates"].get("EUR")
        return f"{c['amount']:,.0f} {c['from']} is {c['converted']:,.2f} {c['to']} (rate {c['rate']}). 1 {r['base']} = {eur} EUR."
    return ""


class RuleAgentModel(BaseChatModel):
    """Deterministic stand-in: tag `[agent:NAME]` in the system prompt selects the behaviour."""

    @property
    def _llm_type(self) -> str:
        return "rule-agent"

    def bind_tools(self, tools: Any, **kwargs: Any) -> RuleAgentModel:  # noqa: ARG002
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
        agent = (re.search(r"\[agent:(\w+)\]", system) or [None, ""])[1]
        t = _trip(messages)
        tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
        if not tool_msgs:
            return ChatResult(generations=[ChatGeneration(message=plan(agent, t))])
        results: dict[str, list[dict[str, Any]]] = {}
        for tm in tool_msgs:
            results.setdefault(tm.name or "", []).append(tool_json(tm))
        try:
            text = compose(agent, t, results)
        except (KeyError, IndexError):
            text = "A tool returned something I could not use."
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


def get_agent_model(settings: Settings) -> BaseChatModel:
    if settings.use_real_llm:
        from langchain_openai import ChatOpenAI

        return ChatOpenAI(
            model=settings.llm_model,
            temperature=0,
            api_key=settings.openai_api_key.get_secret_value(),
            timeout=40,
            max_retries=1,
        )  # type: ignore[union-attr,arg-type]
    return RuleAgentModel()
