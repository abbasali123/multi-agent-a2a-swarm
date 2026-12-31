"""Each agent owns its tools and exposes them as an MCP server. The agent's own LangGraph loop talks to that
server through an MCP client session, and the same server is mounted over streamable HTTP so any other MCP
client (an IDE, the MCP Inspector) can use the tools directly."""

from __future__ import annotations

from collections.abc import Callable

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from swarm.agents import data


def _mcp(name: str) -> FastMCP:
    # Agents are reached by service name inside a private network, so Host-header rebinding checks are off.
    return FastMCP(
        name,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )


def flights_server() -> FastMCP:
    s = _mcp("flights-tools")

    @s.tool()
    def search_flights(origin: str, destination: str, date: str | None = None) -> dict:
        """Search flights between two cities. Returns up to 3 options sorted by price (USD)."""
        return data.search_flights(origin, destination, date)

    @s.tool()
    def get_baggage_policy(airline: str = "any") -> dict:
        """Carry-on and checked baggage rules for an airline."""
        return data.baggage_policy(airline)

    return s


def hotels_server() -> FastMCP:
    s = _mcp("hotels-tools")

    @s.tool()
    def search_hotels(city: str, nights: int = 3, max_price_per_night: float | None = None) -> dict:
        """Find hotels in a city for a number of nights, optionally under a nightly price (USD)."""
        return data.search_hotels(city, nights, max_price_per_night)

    @s.tool()
    def get_neighborhoods(city: str) -> dict:
        """Neighbourhoods of a city with a one-word vibe each."""
        return data.neighborhoods(city)

    return s


def activities_server() -> FastMCP:
    s = _mcp("activities-tools")

    @s.tool()
    def get_weather(city: str, month: str | None = None) -> dict:
        """Typical weather for a city in a month."""
        return data.weather(city, month)

    @s.tool()
    def search_attractions(city: str, interests: list[str] | None = None) -> dict:
        """Attractions in a city matching interests (art, food, history, outdoors, nightlife)."""
        return data.attractions(city, interests)

    @s.tool()
    def get_local_events(city: str, month: str | None = None) -> dict:
        """Festivals and events happening in a city in a month."""
        return data.local_events(city, month)

    return s


def currency_server() -> FastMCP:
    s = _mcp("currency-tools")

    @s.tool()
    def convert(amount: float, from_currency: str, to_currency: str) -> dict:
        """Convert an amount between currencies (USD, EUR, GBP, JPY, CHF, CAD, AUD)."""
        return data.convert(amount, from_currency, to_currency)

    @s.tool()
    def get_rates(base: str = "USD") -> dict:
        """Exchange rates from a base currency."""
        return data.rates(base)

    return s


SERVERS: dict[str, Callable[[], FastMCP]] = {
    "flights": flights_server,
    "hotels": hotels_server,
    "activities": activities_server,
    "currency": currency_server,
}
