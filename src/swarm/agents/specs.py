"""The four specialist agents: what each one is for, what it needs, and how it is prompted."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from swarm.a2a.models import Skill
from swarm.models import Brief


@dataclass
class AgentSpec:
    name: str
    title: str
    description: str
    skills: list[Skill]
    system: str
    required: Callable[[Brief], tuple[str, str] | None]  # (missing field, question to ask) or None
    port: int


def _need_dest(b: Brief) -> tuple[str, str] | None:
    return None if b.destination else ("destination", "Which city are you travelling to?")


def _flights_need(b: Brief) -> tuple[str, str] | None:
    if not b.origin:
        return ("origin", "Which city are you flying from?")
    return _need_dest(b)


def _currency_need(b: Brief) -> tuple[str, str] | None:
    return None if b.budget else ("budget", "What is the budget amount to convert?")


SPECS: dict[str, AgentSpec] = {
    "flights": AgentSpec(
        "flights",
        "Flights agent",
        "Finds and compares flights between two cities, including baggage rules.",
        [
            Skill(
                id="search-flights",
                name="Search flights",
                description="Find the cheapest flights between an origin and a destination city, outbound and return, with prices and baggage rules.",
                tags=["flights", "airfare", "airline", "travel", "baggage"],
                examples=["Find flights from London to Paris in March"],
            )
        ],
        "[agent:flights] You are the flights specialist. Use your tools to find outbound and return flights; make independent tool calls together. "
        "Answer in 2-3 sentences with airline, time and price in USD. Report only what the tools returned: no dates, comments on the budget or advice they did not provide.",
        _flights_need,
        9101,
    ),
    "hotels": AgentSpec(
        "hotels",
        "Hotels agent",
        "Finds places to stay and explains neighbourhoods.",
        [
            Skill(
                id="search-hotels",
                name="Search hotels",
                description="Find hotels in a city for a number of nights within a nightly price limit, and describe the neighbourhoods.",
                tags=["hotels", "accommodation", "stay", "lodging", "neighborhood", "nights"],
                examples=["Hotels in Lisbon for 4 nights under $150"],
            )
        ],
        "[agent:hotels] You are the accommodation specialist. Search hotels and neighbourhoods together, then recommend one with its price per night and total. "
        "Report only what the tools returned: no dates, comments on the budget or advice they did not provide.",
        _need_dest,
        9102,
    ),
    "activities": AgentSpec(
        "activities",
        "Activities agent",
        "Weather, attractions and local events for a destination.",
        [
            Skill(
                id="plan-activities",
                name="Plan activities",
                description="Suggest attractions matching interests, typical weather and local events for a city and month.",
                tags=[
                    "activities",
                    "attractions",
                    "weather",
                    "events",
                    "sightseeing",
                    "museums",
                    "food",
                    "things to do",
                ],
                examples=["What to do in Tokyo in April for food lovers"],
            )
        ],
        "[agent:activities] You are the local-experiences specialist. Check weather, attractions and events together, then summarise in 3 sentences. "
        "Report only what the tools returned: no dates, comments on the budget or advice they did not provide.",
        _need_dest,
        9103,
    ),
    "currency": AgentSpec(
        "currency",
        "Currency agent",
        "Converts budgets between currencies.",
        [
            Skill(
                id="convert-currency",
                name="Convert currency",
                description="Convert a budget between currencies and show exchange rates, for example euros to dollars or pounds to yen.",
                tags=[
                    "currency",
                    "exchange",
                    "fx",
                    "money",
                    "convert",
                    "euro",
                    "dollar",
                    "pound",
                    "yen",
                    "rates",
                ],
                examples=["Convert 2500 EUR to USD"],
            )
        ],
        "[agent:currency] You are the currency specialist. Convert the amount and show rates. Report only what the tools returned: no dates, comments on the budget or advice they did not provide.",
        _currency_need,
        9104,
    ),
}
