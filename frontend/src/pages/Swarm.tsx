import { api } from "../api";
import { usePolling } from "../hooks/usePolling";
import type { Peer } from "../types";
import { TONE } from "../utils";

const MODES: [string, string][] = [["none", "healthy"], ["down", "down (503)"], ["slow", "slow (8s)"], ["error", "tasks fail"]];

function AgentCard({ p, onChange }: { p: Peer; onChange: () => void }) {
  const card = p.card;
  return (
    <section className="card stack" aria-label={card?.name ?? p.url}>
      <header className="row between">
        <h3>{card?.name ?? p.url}</h3>
        <div className="row"><span className={`badge ${TONE[p.up ? "up" : "down"]}`}>{p.up ? "up" : "unreachable"}</span>
          <span className={`badge ${p.breaker === "closed" ? "muted" : "bad"}`}>breaker: {p.breaker}</span></div>
      </header>
      {card ? <>
        <p className="muted">{card.description}</p>
        <ul className="plain">{card.skills.map((s) => (
          <li key={s.id}><strong>{s.name}</strong><br /><span className="small muted">{s.description}</span>
            <div className="row wrap tight">{s.tags.slice(0, 6).map((t) => <span key={t} className="tag">{t}</span>)}</div></li>))}</ul>
        <p className="small muted">A2A {card.protocolVersion} · v{card.version} · streaming {card.capabilities.streaming ? "yes" : "no"} · <code>{card.url}</code></p>
        <div>
          <small className="muted">Break this agent to watch the supervisor cope:</small>
          <div className="row wrap">{MODES.map(([m, label]) => <button key={m} className="chip" onClick={() => void api.chaos(card.name, m).then(onChange)}>{label}</button>)}</div>
        </div>
      </> : <p className="error">{p.error}</p>}
      <p className="small muted">{p.calls} calls · {p.failures} consecutive failures</p>
    </section>
  );
}

export function Swarm() {
  const q = usePolling(api.agents, 3000, []);
  const peers = q.data ?? [];
  return (
    <div className="stack">
      <header className="row between"><div><h1>The swarm</h1><p className="muted">Independent agent services. The supervisor discovers them from their A2A agent cards, so adding an agent is starting a service.</p></div>
        <button className="btn" onClick={() => void api.refresh().then(q.refresh)}>Re-discover</button></header>
      {q.error && <p className="error">{q.error}</p>}
      <div className="grid2">{peers.map((p) => <AgentCard key={p.url} p={p} onChange={q.refresh} />)}</div>
    </div>
  );
}
