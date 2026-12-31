import { useState } from "react";
import { api } from "../api";
import type { Framework } from "../types";

const EXAMPLES = [
  "Plan a 4 night trip from London to Paris in March for 2 people, budget $3000. We love art and food.",
  "Plan a 3 night trip to Paris, we like history",
  "Find hotels in Lisbon for 4 nights under $150",
  "How many dollars is 2500 euros? Please convert it.",
];

export function NewRun() {
  const [prompt, setPrompt] = useState(EXAMPLES[0]);
  const [fw, setFw] = useState<Framework>("langgraph");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function go(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try { const r = await api.start(prompt, fw); window.location.hash = `#/runs/${r.id}`; }
    catch (x) { setErr(x instanceof Error ? x.message : String(x)); setBusy(false); }
  }
  return (
    <div className="stack narrow">
      <h1>Ask the swarm</h1>
      <div className="stack tight">{EXAMPLES.map((x) => <button key={x} type="button" className="chip left" onClick={() => setPrompt(x)}>{x}</button>)}</div>
      <form className="card stack" onSubmit={(e) => void go(e)}>
        <label className="field">Request<textarea rows={4} value={prompt} onChange={(e) => setPrompt(e.target.value)} /></label>
        <fieldset className="field"><legend>Supervisor framework</legend>
          <div className="row">{(["langgraph", "pydanticai"] as const).map((f) => (
            <label key={f} className="check"><input type="radio" name="fw" checked={fw === f} onChange={() => setFw(f)} /> {f === "langgraph" ? "LangGraph (fixed pipeline)" : "PydanticAI (model-driven)"}</label>))}</div>
        </fieldset>
        {err && <p className="error" role="alert">{err}</p>}
        <div><button className="btn primary" disabled={busy || prompt.trim().length < 3}>{busy ? "Starting…" : "Run"}</button></div>
      </form>
    </div>
  );
}
