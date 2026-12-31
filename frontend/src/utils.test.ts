import type { RunEvent } from "./types";
import { agentStates, parseRoute, secs } from "./utils";

const ev = (seq: number, kind: string, agent: string | null = null, data: Record<string, unknown> = {}): RunEvent => ({ seq, t: seq, kind, message: kind, agent, data });

test("agentStates replays the event log", () => {
  const events = [
    ev(1, "select", null, { selected: [{ agent: "flights" }, { agent: "hotels" }] }),
    ev(2, "agent.start", "flights"), ev(3, "agent.start", "hotels"), ev(4, "agent.progress", "hotels"),
    ev(5, "agent.done", "hotels"), ev(6, "agent.unavailable", "flights"),
  ];
  expect(agentStates(events)).toEqual({ flights: "unavailable", hotels: "completed" });
  expect(agentStates(events.slice(0, 1))).toEqual({ flights: "pending", hotels: "pending" });
  expect(agentStates([ev(1, "agent.input", "flights"), ev(2, "handoff", "flights")])).toEqual({ flights: "working" });
});
test("parseRoute and secs", () => {
  expect(parseRoute("#/runs/run-ab12")).toEqual({ name: "run", id: "run-ab12" });
  expect(parseRoute("#/compare").name).toBe("compare");
  expect(parseRoute("").name).toBe("swarm");
  expect(secs(0.5)).toBe("0.50s");
  expect(secs(12.34)).toBe("12.3s");
  expect(secs(null)).toBe("–");
});
