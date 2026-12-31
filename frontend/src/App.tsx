import { useCallback, useEffect, useState } from "react";
import { api, getApiKey, setApiKey } from "./api";
import { Compare } from "./pages/Compare";
import { History } from "./pages/History";
import { NewRun } from "./pages/NewRun";
import { RunDetail } from "./pages/RunDetail";
import { Swarm } from "./pages/Swarm";
import type { AppConfig } from "./types";
import { parseRoute } from "./utils";

const NAV: [string, string, string][] = [["swarm", "#/", "The swarm"], ["new", "#/new", "Ask the swarm"], ["history", "#/history", "Runs"], ["compare", "#/compare", "Compare frameworks"]];

export default function App() {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [needsKey, setNeedsKey] = useState(false);
  const [key, setKey] = useState(getApiKey());
  useEffect(() => {
    const on = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  const load = useCallback(() => {
    api.config().then((c) => { setConfig(c); setNeedsKey(false); }).catch((e: { status?: number }) => setNeedsKey(e.status === 401));
  }, []);
  useEffect(load, [load]);
  const active = route.name === "run" ? "history" : route.name;
  return (
    <div className="shell">
      <aside className="sidebar">
        <a className="brand" href="#/"><span className="logo">⬡</span> Agent Swarm</a>
        <nav aria-label="Main">{NAV.map(([n, href, label]) => <a key={n} href={href} className={active === n ? "nav active" : "nav"}>{label}</a>)}</nav>
        {config && <div className="policy small muted"><strong>Supervisor</strong><div>model: {config.model}</div><div>peer timeout {config.peer_timeout_s}s</div><div>{config.peer_retries} retry · breaker after {config.breaker_threshold}</div></div>}
        <details className="settings"><summary>Settings</summary>
          <label htmlFor="apikey">API key</label><input id="apikey" type="password" value={key} onChange={(e) => setKey(e.target.value)} />
          <button className="btn small" onClick={() => { setApiKey(key); load(); }}>Save</button></details>
      </aside>
      <main className="main" key={`${route.name}${route.id ?? ""}`}>
        {needsKey ? <p className="error">This server requires an API key. Enter it under Settings.</p> : (
          route.name === "run" ? <RunDetail id={route.id!} /> : route.name === "new" ? <NewRun /> : route.name === "history" ? <History /> : route.name === "compare" ? <Compare /> : <Swarm />)}
      </main>
    </div>
  );
}
