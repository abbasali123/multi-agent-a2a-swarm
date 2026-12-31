"""Deterministic travel data behind the agents' tools. It stands in for real flight, hotel, weather and
FX APIs: same inputs give the same outputs, which keeps tests and comparisons reproducible."""

from __future__ import annotations

import hashlib
from typing import Any

AIRLINES = ["Aerovia", "BlueJet", "Cirrus Air", "Northwind Air", "Solstice"]
MONTHS = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]

CITIES: dict[str, dict[str, Any]] = {
    "paris": {
        "country": "France",
        "currency": "EUR",
        "climate": (3, 24),
        "areas": ["Le Marais", "Montmartre", "Latin Quarter"],
        "sights": {
            "art": ["Louvre", "Musée d'Orsay"],
            "food": ["Marché des Enfants Rouges", "Cooking class in Montmartre"],
            "history": ["Notre-Dame", "Sainte-Chapelle"],
            "outdoors": ["Seine cruise", "Luxembourg Gardens"],
            "nightlife": ["Jazz at Duc des Lombards"],
        },
    },
    "tokyo": {
        "country": "Japan",
        "currency": "JPY",
        "climate": (6, 31),
        "areas": ["Shinjuku", "Asakusa", "Shibuya"],
        "sights": {
            "art": ["teamLab Planets", "Mori Art Museum"],
            "food": ["Tsukiji outer market", "Izakaya crawl in Yurakucho"],
            "history": ["Senso-ji", "Meiji Shrine"],
            "outdoors": ["Shinjuku Gyoen", "Mount Takao"],
            "nightlife": ["Golden Gai"],
        },
    },
    "lisbon": {
        "country": "Portugal",
        "currency": "EUR",
        "climate": (9, 28),
        "areas": ["Alfama", "Baixa", "Príncipe Real"],
        "sights": {
            "art": ["MAAT", "Gulbenkian Museum"],
            "food": ["Time Out Market", "Pastéis de Belém"],
            "history": ["Castelo de São Jorge", "Jerónimos Monastery"],
            "outdoors": ["Sintra day trip", "Cascais coast"],
            "nightlife": ["Fado in Alfama"],
        },
    },
    "new york": {
        "country": "USA",
        "currency": "USD",
        "climate": (1, 29),
        "areas": ["Midtown", "Lower Manhattan", "Williamsburg"],
        "sights": {
            "art": ["The Met", "MoMA"],
            "food": ["Chelsea Market", "Smorgasburg"],
            "history": ["Ellis Island", "9/11 Memorial"],
            "outdoors": ["Central Park", "High Line"],
            "nightlife": ["Blue Note jazz"],
        },
    },
    "london": {
        "country": "UK",
        "currency": "GBP",
        "climate": (6, 23),
        "areas": ["Soho", "South Bank", "Shoreditch"],
        "sights": {
            "art": ["Tate Modern", "National Gallery"],
            "food": ["Borough Market", "Dishoom brunch"],
            "history": ["Tower of London", "Westminster Abbey"],
            "outdoors": ["Hampstead Heath", "Thames Path"],
            "nightlife": ["Ronnie Scott's"],
        },
    },
}
EUROPE = {"paris", "london", "lisbon"}
RATES_USD = {
    "USD": 1.0,
    "EUR": 0.92,
    "GBP": 0.79,
    "JPY": 151.0,
    "CHF": 0.88,
    "CAD": 1.36,
    "AUD": 1.52,
}


def _n(*parts: Any) -> int:
    return int.from_bytes(
        hashlib.sha256("|".join(str(p).lower() for p in parts).encode()).digest()[:4], "big"
    )


def city_info(city: str) -> dict[str, Any]:
    c = CITIES.get(city.strip().lower())
    if c:
        return c
    n = _n("city", city)  # unknown cities still get a coherent profile
    return {
        "country": "Unknown",
        "currency": "USD",
        "climate": (n % 8, 20 + n % 10),
        "areas": [f"{city.title()} Centre", f"{city.title()} Old Town"],
        "sights": {
            "history": [f"{city.title()} Old Town walk"],
            "food": [f"{city.title()} central market"],
            "outdoors": [f"{city.title()} city park"],
        },
    }


def search_flights(origin: str, destination: str, date: str | None = None) -> dict[str, Any]:
    out = []
    for i in range(3):
        n = _n("flight", origin, destination, date or "flex", i)
        dep = 6 + (n % 14)
        dur = 2 + (_n("dur", origin, destination) % 10)
        if origin.lower() in EUROPE and destination.lower() in EUROPE:
            dur = 1 + _n("dur", origin, destination) % 3  # short hop
        out.append({"airline": AIRLINES[n % len(AIRLINES)], "flight": f"{AIRLINES[n % len(AIRLINES)][:2].upper()}{100 + n % 900}",
                    "depart": f"{dep:02d}:{(n >> 8) % 4 * 15:02d}", "duration_h": dur, "stops": (n >> 4) % 2 if dur > 5 else 0,
                    "price_usd": 120 + dur * 38 + (n % 140) - i * 12})  # fmt: skip
    return {
        "origin": origin,
        "destination": destination,
        "date": date or "flexible",
        "options": sorted(out, key=lambda o: o["price_usd"]),
    }


def baggage_policy(airline: str = "any") -> dict[str, Any]:
    n = _n("bag", airline)
    return {
        "airline": airline,
        "carry_on_kg": 7 + n % 4,
        "checked_bags_included": n % 2,
        "checked_bag_fee_usd": 40 + n % 4 * 10,
    }


def search_hotels(
    city: str, nights: int = 3, max_price_per_night: float | None = None
) -> dict[str, Any]:
    info, hotels = city_info(city), []
    for i, area in enumerate(info["areas"] + [info["areas"][0]]):
        n = _n("hotel", city, i)
        stars = 3 + n % 3
        hotels.append({"name": ["Hotel", "Maison", "Boutique", "Grand"][n % 4] + f" {area.split()[-1]}", "area": area, "stars": stars,
                       "price_per_night_usd": 60 + stars * 28 + n % 45, "rating": round(7.4 + (n % 20) / 10, 1)})  # fmt: skip
    if max_price_per_night is not None:
        hotels = [h for h in hotels if h["price_per_night_usd"] <= max_price_per_night]
    for h in hotels:
        h["total_usd"] = h["price_per_night_usd"] * nights
    return {
        "city": city,
        "nights": nights,
        "hotels": sorted(hotels, key=lambda h: -h["rating"]),
        "filtered_by_max_price": max_price_per_night,
    }


def neighborhoods(city: str) -> dict[str, Any]:
    info = city_info(city)
    return {
        "city": city,
        "areas": [
            {"name": a, "vibe": ["lively", "quiet", "historic", "trendy"][_n("vibe", city, a) % 4]}
            for a in info["areas"]
        ],
    }


def weather(city: str, month: str | None = None) -> dict[str, Any]:
    lo, hi = city_info(city)["climate"]
    idx = MONTHS.index(month.lower()) if month and month.lower() in MONTHS else 5
    swing = abs(idx - 6) / 6  # coldest in January, warmest in July
    high, low = round(hi - 14 * swing), round(lo - 6 * swing + 3)
    rain = 4 + _n("rain", city, idx) % 9
    return {"city": city, "month": MONTHS[idx], "avg_high_c": high, "avg_low_c": low, "rain_days": rain,
            "summary": "warm and mostly dry" if high >= 22 and rain < 8 else "mild with showers" if high >= 12 else "cold, pack layers"}  # fmt: skip


def attractions(city: str, interests: list[str] | None = None) -> dict[str, Any]:
    sights = city_info(city)["sights"]
    picks = [i.lower() for i in (interests or []) if i.lower() in sights] or list(sights)[:3]
    return {
        "city": city,
        "matched_interests": picks,
        "attractions": [{"name": s, "category": k} for k in picks for s in sights[k]],
    }


def local_events(city: str, month: str | None = None) -> dict[str, Any]:
    n = _n("event", city, month or "any")
    kinds = [
        "street food festival",
        "open-air concert series",
        "design week",
        "night market",
        "film festival",
    ]
    return {
        "city": city,
        "month": month or "any",
        "events": [
            {"name": f"{city.title()} {kinds[n % 5]}", "when": "first weekend"},
            {"name": f"{city.title()} {kinds[(n >> 3) % 5]}", "when": "mid-month"},
        ],
    }


def convert(amount: float, from_ccy: str, to_ccy: str) -> dict[str, Any]:
    f, t = from_ccy.upper(), to_ccy.upper()
    if f not in RATES_USD or t not in RATES_USD:
        raise ValueError(f"unsupported currency: {f if f not in RATES_USD else t}")
    rate = RATES_USD[t] / RATES_USD[f]
    return {
        "amount": amount,
        "from": f,
        "to": t,
        "rate": round(rate, 6),
        "converted": round(amount * rate, 2),
    }


def rates(base: str = "USD") -> dict[str, Any]:
    b = base.upper()
    if b not in RATES_USD:
        raise ValueError(f"unsupported currency: {b}")
    return {
        "base": b,
        "rates": {k: round(v / RATES_USD[b], 6) for k, v in RATES_USD.items() if k != b},
    }
