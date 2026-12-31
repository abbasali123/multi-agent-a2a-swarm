"""Tool search: pick the few agents whose skills fit the request instead of showing the model every skill of every agent."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from swarm.a2a.models import Skill
from swarm.agents.data import city_info
from swarm.models import Brief

STOP = {
    "what",
    "how",
    "do",
    "does",
    "when",
    "where",
    "who",
    "which",
    "can",
    "you",
    "us",
    "be",
    "meaning",
    "a",
    "an",
    "the",
    "and",
    "or",
    "of",
    "to",
    "in",
    "for",
    "on",
    "with",
    "my",
    "me",
    "i",
    "we",
    "is",
    "are",
    "from",
    "at",
    "by",
    "it",
    "that",
    "this",
    "find",
    "plan",
    "please",
    "need",
    "want",
}
FULL_TRIP = re.compile(r"\b(plan|trip|itinerary|holiday|vacation|getaway|travel)\b", re.I)
FX = re.compile(r"\b(convert|exchange|currency|fx|rates?)\b", re.I)


def tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if w in STOP:
            continue
        out.append(w[:-1] if len(w) > 3 and w.endswith("s") else w)
    return out


@dataclass
class Selection:
    agent: str
    score: float
    reason: str


def rank(query: str, catalog: list[tuple[str, Skill]]) -> list[tuple[str, float, list[str]]]:
    """BM25-flavoured scoring of each agent's skills against the query. Returns (agent, score, matched terms)."""
    docs = [
        (a, tokens(f"{s.name} {s.description} {' '.join(s.examples)}"), tokens(" ".join(s.tags)))
        for a, s in catalog
    ]
    n = len(docs) or 1
    df: dict[str, int] = {}
    for _, body, tags in docs:
        for t in set(body) | set(tags):
            df[t] = df.get(t, 0) + 1
    q = set(tokens(query))
    out = []
    for agent, body, tags in docs:
        hits = [t for t in q if t in body or t in tags]
        score = sum(
            math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5)) * (2.0 if t in tags else 1.0)
            for t in hits
        )
        out.append((agent, score, sorted(hits)))
    return sorted(out, key=lambda x: -x[1])


def select_agents(
    prompt: str,
    brief: Brief,
    catalog: list[tuple[str, Skill]],
    limit: int = 4,
    threshold: float = 1.0,
) -> list[Selection]:
    available = {a for a, _ in catalog}
    chosen: dict[str, Selection] = {}
    for agent, score, hits in rank(prompt, catalog):
        if score >= threshold:
            chosen[agent] = Selection(agent, round(score, 2), f"skills match: {', '.join(hits)}")
    if FULL_TRIP.search(prompt):
        for agent in ("flights", "hotels", "activities"):
            if (
                agent in available
                and agent not in chosen
                and (agent != "flights" or brief.destination)
            ):
                chosen[agent] = Selection(agent, 0.5, "full trip request")
    if FULL_TRIP.search(prompt) and brief.budget and brief.destination and "currency" in available:
        dest_ccy = city_info(brief.destination)["currency"]
        if dest_ccy != brief.currency and "currency" not in chosen:
            chosen["currency"] = Selection(
                "currency", 0.5, f"budget is in {brief.currency}, destination uses {dest_ccy}"
            )
    if not chosen and brief.destination:
        for agent in ("activities", "hotels"):
            if agent in available:
                chosen[agent] = Selection(agent, 0.1, "default for a destination")
    return sorted(chosen.values(), key=lambda s: -s.score)[:limit]
