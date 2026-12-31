"""Drive a running stack through the interesting cases and capture the UI for the README.

docker compose up -d --build
python scripts/capture_screenshots.py        # needs playwright and a Chrome install
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright

WEB = os.environ.get("WEB_URL", "http://localhost:3000")
OUT = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
OUT.mkdir(parents=True, exist_ok=True)
FULL = "Plan a 4 night trip from London to Paris in March for 2 people, budget $3000. We love art and food."
NEEDS_INPUT = "Plan a 3 night trip to Paris, we like history"


def wait(c: httpx.Client, rid: str, *statuses: str, timeout: int = 120) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        r = c.get(f"/api/runs/{rid}").json()
        if r["status"] in statuses:
            return r
        time.sleep(1.5)
    raise TimeoutError(f"{rid} never reached {statuses}")


def start(c: httpx.Client, prompt: str, framework: str) -> str:
    return c.post("/api/runs", json={"prompt": prompt, "framework": framework}).json()["id"]


def main() -> None:
    c = httpx.Client(base_url=WEB, timeout=30)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1280, "height": 900}, device_scale_factor=2)

        def shot(route: str, ready: str, name: str) -> None:
            page.goto(WEB + "/")
            page.evaluate(f"location.hash = '{route}'")
            page.reload()
            page.wait_for_selector(ready)
            page.wait_for_timeout(1500)
            page.screenshot(path=str(OUT / f"{name}.png"), full_page=True)
            print("shot", name)

        for a in ("flights", "hotels", "activities", "currency"):
            c.post(f"/api/agents/{a}/chaos", json={"mode": "none"})
        ok = start(c, FULL, "langgraph")
        wait(c, ok, "completed")
        ask = start(c, NEEDS_INPUT, "langgraph")
        wait(c, ask, "input-required")
        shot("#/", "text=The swarm", "01-swarm")
        shot(f"#/runs/{ok}", "text=Budget check", "02-run-completed")
        shot(f"#/runs/{ask}", "text=needs something", "03-input-required")
        shot("#/new", "text=Ask the swarm", "07-new-run")

        c.post("/api/agents/flights/chaos", json={"mode": "down"})
        deg = start(c, FULL, "pydanticai")
        wait(c, deg, "completed")
        c.post("/api/agents/flights/chaos", json={"mode": "none"})
        shot(f"#/runs/{deg}", "text=Not available", "04-peer-down")

        c.post(f"/api/runs/{ask}/reply", json={"text": "Berlin"})
        wait(c, ask, "completed")
        c.post("/api/compare/run")
        time.sleep(2)
        end = time.time() + 600
        while time.time() < end and c.get("/api/compare").json()["running"]:
            time.sleep(3)
        shot("#/history", "text=Runs", "05-history")
        shot("#/compare", "text=Scenarios", "06-compare")
        browser.close()


if __name__ == "__main__":
    main()
