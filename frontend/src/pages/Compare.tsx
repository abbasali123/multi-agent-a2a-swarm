import { api } from "../api";
import { usePolling } from "../hooks/usePolling";
import type { Cell, Framework } from "../types";
import { secs } from "../utils";

const FW: Framework[] = ["langgraph", "pydanticai"];

function CellView({ c }: { c: Cell }) {
  const failed = Object.entries(c.checks).filter(([, ok]) => !ok).map(([k]) => k);
  return <td title={failed.join(", ")}><span className={`badge ${c.passed ? "good" : "bad"}`}>{c.passed ? "pass" : "fail"}</span> <span className="muted small">{secs(c.wall_s)} · {c.llm_calls} calls</span></td>;
}

export function Compare() {
  const q = usePolling(api.compare, 2000, []);
  const st = q.data;
  const rep = st?.report;
  const maxWall = rep ? Math.max(...FW.map((f) => rep.summary[f].avg_wall_s), 0.001) : 1;
  return (
    <div className="stack">
      <header className="row between"><div><h1>Framework comparison</h1><p className="muted">The same scenarios through two supervisors over the same four agents.</p></div>
        <button className="btn primary" disabled={st?.running} onClick={() => void api.runCompare().then(q.refresh)}>{st?.running ? "Running…" : "Run comparison"}</button></header>
      {st?.error && <p className="error">{st.error}</p>}
      {!rep ? <div className="card empty"><h3>No report yet</h3><p className="muted">Run the comparison to generate one.</p></div> : <>
        <div className="grid2">{FW.map((f) => { const s = rep.summary[f]; return (
          <section key={f} className="card stack" aria-label={f}>
            <h3>{f}</h3>
            <div className="kpis">
              <div className="kpi"><small className="muted">passed</small><strong>{s.passed}/{s.total}</strong></div>
              <div className="kpi"><small className="muted">avg time</small><strong>{secs(s.avg_wall_s)}</strong></div>
              <div className="kpi"><small className="muted">model calls</small><strong>{s.llm_calls}</strong></div>
              <div className="kpi"><small className="muted">tokens</small><strong>{(s.input_tokens + s.output_tokens).toLocaleString()}</strong></div>
              <div className="kpi"><small className="muted">code lines</small><strong>{rep.code_lines[f]}</strong></div>
            </div>
            <div className="bar"><span style={{ width: `${(s.avg_wall_s / maxWall) * 100}%` }} /></div>
            <ul className="plain small">{rep.notes[f].map((n) => <li key={n}>{n}</li>)}</ul>
          </section>); })}</div>
        <section className="card scroll"><h3>Scenarios</h3>
          <table className="table"><thead><tr><th>Scenario</th>{FW.map((f) => <th key={f}>{f}</th>)}</tr></thead>
            <tbody>{rep.scenarios.map((r) => <tr key={r.scenario}><td><strong>{r.title}</strong><br /><small className="muted">{r.prompt}</small></td>{FW.map((f) => <CellView key={f} c={r[f]} />)}</tr>)}</tbody></table>
          <p className="small muted">Run in {rep.mode} mode. {rep.mode === "offline" ? "Both supervisors use deterministic stand-in models, so this measures orchestration, not model quality." : "Real model calls; cost is at gpt-4o-mini prices."}</p>
        </section>
      </>}
    </div>
  );
}
