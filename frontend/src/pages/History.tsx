import { api } from "../api";
import { usePolling } from "../hooks/usePolling";
import { TONE, when } from "../utils";

export function History() {
  const q = usePolling(api.runs, 3000, []);
  const rows = q.data ?? [];
  return (
    <div className="stack">
      <header className="row between"><h1>Runs</h1><a className="btn primary" href="#/new">New run</a></header>
      {q.data && rows.length === 0 ? <div className="card empty"><h3>No runs yet</h3><a className="btn primary" href="#/new">Ask the swarm</a></div> : (
        <div className="card scroll"><table className="table"><thead><tr><th>Request</th><th>Framework</th><th>Status</th><th>Started</th></tr></thead>
          <tbody>{rows.map((r) => (
            <tr key={r.id}><td><a href={`#/runs/${r.id}`}>{r.prompt.length > 90 ? `${r.prompt.slice(0, 90)}…` : r.prompt}</a></td>
              <td>{r.framework}</td><td><span className={`badge ${TONE[r.status]}`}>{r.status}</span></td><td>{when(r.created_at)}</td></tr>))}</tbody></table></div>
      )}
    </div>
  );
}
