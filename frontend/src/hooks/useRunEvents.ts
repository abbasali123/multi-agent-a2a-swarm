import { useEffect, useState } from "react";
import { api, streamUrl } from "../api";
import type { RunEvent } from "../types";

/** The live event log of a run over SSE, with polling where EventSource is unavailable. */
export function useRunEvents(id: string, onDone?: () => void, nonce = 0) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [live, setLive] = useState(false);
  useEffect(() => {
    if (nonce === 0) setEvents([]);
    let closed = false;
    const merge = (list: RunEvent[]) => setEvents((cur) => { const seen = new Set(cur.map((e) => e.seq)); const add = list.filter((e) => !seen.has(e.seq)); return add.length ? [...cur, ...add].sort((a, b) => a.seq - b.seq) : cur; });
    if (typeof EventSource === "undefined") {
      const tick = () => api.run(id).then((r) => !closed && Array.isArray(r.events) && merge(r.events)).catch(() => undefined);
      void tick();
      const t = setInterval(tick, 1500);
      return () => { closed = true; clearInterval(t); };
    }
    const es = new EventSource(streamUrl(id, 0));
    es.onopen = () => setLive(true);
    es.addEventListener("event", (m) => merge([JSON.parse((m as MessageEvent).data) as RunEvent]));
    es.addEventListener("done", () => { setLive(false); es.close(); onDone?.(); });
    es.onerror = () => setLive(false);
    return () => { closed = true; es.close(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id, nonce]);
  return { events, live };
}
