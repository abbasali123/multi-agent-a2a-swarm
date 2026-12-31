import type { AgentState, RunEvent, RunStatus } from "./types";

export type Route = { name: "swarm" | "new" | "history" | "compare" | "run"; id?: string };
export function parseRoute(hash: string): Route {
  const n = hash.replace(/^#\/?/, "");
  const m = /^runs\/([\w-]+)$/.exec(n);
  if (m) return { name: "run", id: m[1] };
  return { name: (["new", "history", "compare"].includes(n) ? n : "swarm") as Route["name"] };
}
export const TONE: Record<AgentState | RunStatus | "up" | "down", string> = {
  pending: "muted", working: "info", completed: "good", "input-required": "warn", failed: "bad", skipped: "muted", unavailable: "bad",
  running: "info", up: "good", down: "bad",
};
export const secs = (x: number | null | undefined): string => (x == null ? "–" : x < 10 ? `${x.toFixed(2)}s` : `${x.toFixed(1)}s`);
export const when = (t: number): string => new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });

/** Where each agent is, replayed from the event log. */
export function agentStates(events: RunEvent[], selected: string[] = []): Record<string, AgentState> {
  const st: Record<string, AgentState> = Object.fromEntries(selected.map((a) => [a, "pending" as AgentState]));
  for (const e of events) {
    if (!e.agent) {
      if (e.kind === "select") for (const s of ((e.data.selected as { agent: string }[]) ?? [])) st[s.agent] ??= "pending";
      continue;
    }
    if (e.kind === "agent.start" || e.kind === "agent.progress") st[e.agent] = "working";
    else if (e.kind === "agent.done") st[e.agent] = "completed";
    else if (e.kind === "agent.input") st[e.agent] = "input-required";
    else if (e.kind === "agent.failed") st[e.agent] = "failed";
    else if (e.kind === "agent.unavailable") st[e.agent] = "unavailable";
    else if (e.kind === "handoff") st[e.agent] = "working";
  }
  return st;
}
