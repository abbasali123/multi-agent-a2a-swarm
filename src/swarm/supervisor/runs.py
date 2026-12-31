"""Runs: persisted in SQLite, with a live event log other processes (the UI) can follow."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from swarm.models import RunResult
from swarm.supervisor.common import RunCtx, Supervisor
from swarm.supervisor.registry import Registry

TERMINAL = {
    "completed",
    "failed",
    "input-required",
}  # "input-required" ends this stretch of work until the user replies


class Store:
    def __init__(self, path: str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock, self.db:
            self.db.executescript(
                """CREATE TABLE IF NOT EXISTS runs (
                     id TEXT PRIMARY KEY, prompt TEXT NOT NULL, framework TEXT NOT NULL, status TEXT NOT NULL,
                     created_at REAL NOT NULL, finished_at REAL, result TEXT, events TEXT NOT NULL DEFAULT '[]', error TEXT);
                   CREATE TABLE IF NOT EXISTS reports (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, data TEXT NOT NULL);"""
            )

    def _row(self, r: sqlite3.Row | None) -> dict[str, Any] | None:
        if r is None:
            return None
        d = dict(r)
        d["result"] = json.loads(d["result"]) if d["result"] else None
        d["events"] = json.loads(d["events"])
        return d

    def create(self, prompt: str, framework: str) -> dict[str, Any]:
        rid = "run-" + uuid.uuid4().hex[:8]
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO runs (id, prompt, framework, status, created_at) VALUES (?,?,?,?,?)",
                (rid, prompt, framework, "running", time.time()),
            )
        return self.get(rid)  # type: ignore[return-value]

    def get(self, rid: str) -> dict[str, Any] | None:
        with self.lock:
            return self._row(self.db.execute("SELECT * FROM runs WHERE id=?", (rid,)).fetchone())

    def list(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        out = [self._row(r) for r in rows]
        for r in out:
            r["events"] = len(r["events"])  # type: ignore[index]
        return out  # type: ignore[return-value]

    def update(self, rid: str, **f: Any) -> None:
        cols = {"status", "finished_at", "result", "events", "error"}
        assert set(f) <= cols
        vals = [
            json.dumps(v) if k in ("result", "events") and v is not None else v
            for k, v in f.items()
        ]
        with self.lock, self.db:
            self.db.execute(
                f"UPDATE runs SET {', '.join(k + '=?' for k in f)} WHERE id=?", (*vals, rid)
            )

    def save_report(self, data: dict[str, Any]) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO reports (created_at, data) VALUES (?,?)",
                (time.time(), json.dumps(data)),
            )

    def latest_report(self) -> dict[str, Any] | None:
        with self.lock:
            r = self.db.execute("SELECT * FROM reports ORDER BY id DESC LIMIT 1").fetchone()
        return {**json.loads(r["data"]), "created_at": r["created_at"]} if r else None


class RunManager:
    def __init__(
        self,
        store: Store,
        registry: Registry,
        supervisors: dict[str, Supervisor],
        max_concurrent: int = 8,
    ):
        self.store, self.registry, self.supervisors = store, registry, supervisors
        self.sem = asyncio.Semaphore(max_concurrent)
        self.subs: dict[str, list[asyncio.Queue]] = {}
        self.tasks: set[asyncio.Task] = set()

    # ------------------------------------------------------------------ events
    def _ctx(self, rid: str, events: list[dict[str, Any]]) -> RunCtx:
        t0 = time.perf_counter()

        async def emit(
            kind: str, message: str, agent: str | None = None, data: dict[str, Any] | None = None
        ) -> None:
            ev = {
                "seq": len(events) + 1,
                "t": round(time.perf_counter() - t0, 3),
                "kind": kind,
                "message": message,
                "agent": agent,
                "data": data or {},
            }
            events.append(ev)
            self.store.update(rid, events=events)
            for q in self.subs.get(rid, []):
                q.put_nowait(ev)

        return RunCtx(self.registry, emit)

    # ------------------------------------------------------------------ lifecycle
    async def start(self, prompt: str, framework: str) -> dict[str, Any]:
        if framework not in self.supervisors:
            raise ValueError(f"unknown framework {framework!r}")
        run = self.store.create(prompt, framework)
        self._spawn(self._execute(run["id"], prompt, framework, None, None))
        return run

    async def reply(self, rid: str, text: str) -> dict[str, Any]:
        run = self.store.get(rid)
        if run is None:
            raise KeyError(rid)
        if run["status"] != "input-required":
            raise ValueError(f"run is {run['status']}, not waiting for input")
        self.store.update(rid, status="running")
        self._spawn(
            self._execute(
                rid, run["prompt"], run["framework"], RunResult.model_validate(run["result"]), text
            )
        )
        return self.store.get(rid)  # type: ignore[return-value]

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    async def _execute(
        self, rid: str, prompt: str, framework: str, prior: RunResult | None, reply: str | None
    ) -> None:
        events = self.store.get(rid)["events"]  # type: ignore[index]
        ctx = self._ctx(rid, events)
        sup = self.supervisors[framework]
        async with self.sem:
            try:
                await ctx.emit(
                    "run.started" if prior is None else "run.resumed",
                    f"{framework} supervisor {'started' if prior is None else 'resumed'}",
                    None,
                    None,
                )
                result = await (
                    sup.run(prompt, ctx)
                    if prior is None
                    else sup.reply(prior, prompt, reply or "", ctx)
                )  # type: ignore[attr-defined]
                status = "input-required" if result.pending_question else "completed"
                self.store.update(
                    rid, status=status, result=result.model_dump(), finished_at=time.time()
                )
                await ctx.emit(
                    "run.waiting" if status == "input-required" else "run.completed",
                    result.pending_question["question"] if result.pending_question else "Done",
                    None,
                    None,
                )  # type: ignore[index]
            except Exception as e:  # a supervisor bug must not leave the run "running" forever
                self.store.update(
                    rid, status="failed", error=f"{type(e).__name__}: {e}", finished_at=time.time()
                )
                await ctx.emit("run.failed", f"{type(e).__name__}: {e}", None, None)
        for q in self.subs.get(rid, []):
            q.put_nowait(None)

    async def follow(self, rid: str, after: int = 0) -> AsyncIterator[dict[str, Any] | None]:
        """Yield stored events first, then live ones; None when the run stops (finished or waiting for input)."""
        q: asyncio.Queue = asyncio.Queue()
        self.subs.setdefault(rid, []).append(q)
        try:
            seen = after
            for ev in self.store.get(rid)["events"]:  # type: ignore[index]
                if ev["seq"] > seen:
                    seen = ev["seq"]
                    yield ev
            if self.store.get(rid)["status"] in TERMINAL:  # type: ignore[index]
                yield None
                return
            while True:
                ev = await q.get()
                if ev is None:
                    yield None
                    return
                if ev["seq"] > seen:
                    seen = ev["seq"]
                    yield ev
        finally:
            self.subs[rid].remove(q)
