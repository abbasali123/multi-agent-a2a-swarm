"""Rule-based extraction of a Brief from free text. Used offline, and as a fallback when the model fails."""

from __future__ import annotations

import re

from swarm.agents.data import CITIES, MONTHS, RATES_USD
from swarm.models import Brief

INTEREST_WORDS = {
    "art": ["art", "museum", "museums", "gallery", "galleries"],
    "food": ["food", "eat", "eating", "restaurant", "restaurants", "cuisine", "foodie"],
    "history": ["history", "historic", "historical", "monuments"],
    "outdoors": ["hike", "hiking", "outdoors", "nature", "parks", "walking"],
    "nightlife": ["nightlife", "jazz", "bars", "clubs", "music"],
}
SYMBOL = {"$": "USD", "€": "EUR", "£": "GBP"}
WORD_CCY = {
    "dollar": "USD",
    "dollars": "USD",
    "usd": "USD",
    "euro": "EUR",
    "euros": "EUR",
    "eur": "EUR",
    "pound": "GBP",
    "pounds": "GBP",
    "gbp": "GBP",
    "yen": "JPY",
    "jpy": "JPY",
}


def _cities_in(text: str) -> list[tuple[int, str]]:
    low = text.lower()
    found = [(m.start(), c) for c in CITIES for m in re.finditer(rf"\b{re.escape(c)}\b", low)]
    return sorted(found)


def parse_brief(text: str) -> Brief:
    b = Brief()
    low = text.lower()
    cities = _cities_in(text)
    m = re.search(
        r"\bfrom\s+([A-Za-z][A-Za-z .]*?)\s+to\s+([A-Za-z][A-Za-z .]*?)(?=\s+(?:for|in|on|with|under|around|and|next|this)\b|[,.;!?]|$)",
        text,
    )
    if m:
        b.origin, b.destination = m.group(1).strip().title(), m.group(2).strip().title()
    else:
        for pos, c in cities:
            if re.search(r"\bfrom\s+$", low[:pos]) and b.origin is None:
                b.origin = c.title()
            elif b.destination is None:
                b.destination = c.title()
        if b.destination is None:
            m2 = re.search(
                r"\b(?:trip|travel|fly|flight|go|visit|holiday|vacation)\s+(?:to\s+)?([A-Z][a-zA-Z]+(?: [A-Z][a-zA-Z]+)?)",
                text,
            )
            if m2:
                b.destination = m2.group(1).strip()
    if b.origin and b.origin.lower() == (b.destination or "").lower():
        b.origin = None
    m = re.search(r"(\d+)\s*(?:nights?|days?)\b", low)
    if m:
        b.nights = max(1, min(60, int(m.group(1))))
    elif "weekend" in low:
        b.nights = 2
    elif re.search(r"\bweek\b", low):
        b.nights = 7
    for mo in MONTHS:
        if re.search(rf"\b{mo}\b", low):
            b.month = mo
            break
    d = re.search(r"\b(20\d\d-\d\d-\d\d)\b", text)
    if d:
        b.depart_date = d.group(1)
    m = re.search(
        r"([$€£])\s?(\d[\d,]*(?:\.\d+)?)|(\d[\d,]*(?:\.\d+)?)\s*(dollars?|usd|euros?|eur|pounds?|gbp)\b|budget(?: of| is)?\s*(?:around |about )?(\d[\d,]*)",
        text,
        re.I,
    )
    if m:
        amount = m.group(2) or m.group(3) or m.group(5)
        b.budget = float(amount.replace(",", ""))
        if m.group(1):
            b.currency = SYMBOL[m.group(1)]
        elif m.group(4):
            b.currency = WORD_CCY[m.group(4).lower()]
        for code in RATES_USD:  # "budget 3000 EUR"
            if re.search(rf"\b{code.lower()}\b", low) and not m.group(1):
                b.currency = code
    b.interests = [
        k for k, words in INTEREST_WORDS.items() if any(re.search(rf"\b{w}\b", low) for w in words)
    ]
    m = re.search(r"(\d+)\s*(?:people|travell?ers|adults|of us)", low)
    if m:
        b.travelers = int(m.group(1))
    elif re.search(r"\b(couple|two of us|my partner|with my wife|with my husband)\b", low):
        b.travelers = 2
    return b
