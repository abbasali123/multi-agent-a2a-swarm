import { useState } from "react";
import { api } from "../api";
import { Markdown } from "../components/Markdown";
import { SwarmMap } from "../components/SwarmMap";
import { useRunEvents } from "../hooks/useRunEvents";
import { usePolling } from "../hooks/usePolling";
import type { AgentResult, RunEvent } from "../types";
import { TONE, agentStates, secs } from "../utils";

function Log({ events, live }: { events: RunEvent[]; live: boolean }) {
  return (
    <section className="card">
      <header className="row between"><h3>Event log</h3>{live && <span className="badge info">● live</span>}</header>
      <ol className="log">{events.map((e) => (
        <li key={e.seq} className={e.kind.includes("fail") || e.kind.includes("unavailable") ? "bad" : e.kind === "handoff" || e.kind === "agent.input" ? "warn" : ""}>
          <span className="t">{secs(e.t)}</span><span className="k">{e.agent ?? e.kind.split(".")[0]}</span><span>{e.message}</span></li>))}</ol>
    </section>
  );
}

function ResultCard({ r }: { r: AgentResult }) {
  return (
    <section className="card stack" aria-label={`${r.agent} result`}>
      <header className="row between"><h3>{r.agent}</h3><div className="row"><span className={`badge ${TONE[r.state]}`}>{r.state}</span><span className="muted small">{secs(r.duration_s)}{r.attempts > 1 ? ` · ${r.attempts} attempts` : ""}</span></div></header>
      {r.text && <p className="small">{r.text}</p>}
      {r.error && <p className="error small">{r.error}</p>}
      {r.tool_calls.length > 0 && <details><summary>{r.tool_calls.length} MCP tool calls (run in parallel inside the agent)</summary>
        <ul className="plain">{r.tool_calls.map((c, i) => <li key={i}><code>{c.name}</code> <span className="muted small">{JSON.stringify(c.args)}</span></li>)}</ul></details>}
      {r.task_id && <p className="small muted">A2A task <code>{r.task_id.slice(0, 12)}</code></p>}
    </section>
  );
}

export function RunDetail({ id }: { id: string }) {
  const [nonce, setNonce] = useState(0);
  const [text, setText] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const run = usePolling(() => api.run(id), 1500, [id], true);
  const { events, live } = useRunEvents(id, () => void run.refresh(), nonce);
  const r = run.data;
  if (run.error && !r) return <p className="error">{run.error}</p>;
  if (!r) return <p className="muted">Loading…</p>;
  const res = r.result;
  const states = agentStates(events, res?.selected);
  async function send(e: React.FormEvent) {
    e.preventDefault(); setErr(null);
    try { await api.reply(id, text); setText(""); setNonce((n) => n + 1); void run.refresh(); }
    catch (x) { setErr(x instanceof Error ? x.message : String(x)); }
  }
  return (
    <div className="stack">
      <header className="row between">
        <div><a href="#/history" className="small">← runs</a><h1>{r.prompt}</h1>
          <p className="muted small">{r.framework} · {res ? `${res.llm_calls} model calls, ${res.input_tokens + res.output_tokens} tokens` : "running"}</p></div>
        <div className="row">{res?.degraded && <span className="badge warn">degraded</span>}<span className={`badge ${TONE[r.status]}`}>{r.status}</span></div>
      </header>
      <div className="two">
        <section className="card"><h3>Swarm</h3><SwarmMap agents={states} framework={r.framework} /></section>
        <Log events={events} live={live} />
      </div>
      {r.status === "input-required" && res?.pending_question && (
        <form className="card stack ask" onSubmit={(e) => void send(e)}>
          <h3>The {res.pending_question.agent} agent needs something</h3>
          <p>{res.pending_question.question}</p>
          <div className="row"><input aria-label="Your answer" value={text} onChange={(e) => setText(e.target.value)} style={{ flex: 1 }} />
            <button className="btn primary" disabled={!text.trim()}>Answer</button></div>
          <p className="small muted">Your answer goes straight to that agent on its existing A2A task (a handoff), then the plan is finished.</p>
          {err && <p className="error" role="alert">{err}</p>}
        </form>
      )}
      {r.error && <p className="card error">{r.error}</p>}
      {res?.answer && <section className="card"><Markdown text={res.answer} /></section>}
      {res && Object.keys(res.results).length > 0 && <div className="grid2">{Object.values(res.results).map((x) => <ResultCard key={x.agent} r={x} />)}</div>}
    </div>
  );
}
