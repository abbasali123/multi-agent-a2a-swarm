import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "./App";
import type { Peer, Run } from "./types";

const CONFIG = { model: "rule-based", peer_timeout_s: 20, peer_retries: 1, breaker_threshold: 3, breaker_cooldown_s: 30, frameworks: ["langgraph", "pydanticai"] };
const peer = (name: string, o: Partial<Peer> = {}): Peer => ({
  name, url: `http://${name}:9100`, up: true, error: null, breaker: "closed", failures: 0, calls: 2,
  card: { name, description: `${name} agent`, url: `http://${name}`, version: "1.0.0", protocolVersion: "0.3.0", capabilities: { streaming: true },
    skills: [{ id: "s", name: `${name} skill`, description: "does things", tags: ["travel"], examples: [] }] }, ...o,
});
const run = (o: Partial<Run> = {}): Run => ({
  id: "run-1", prompt: "Plan a trip to Paris", framework: "langgraph", status: "completed", created_at: 1_700_000_000, finished_at: 1_700_000_010, error: null, events: [],
  result: { answer: "# Paris\n\n## Flights\nCheap **flight**", brief: {}, selected: ["flights"], degraded: false, pending_question: null, llm_calls: 2, input_tokens: 10, output_tokens: 5,
    results: { flights: { agent: "flights", state: "completed", task_id: "abcdef1234567890", request: "", text: "Cheap flight", error: null, duration_s: 0.4, attempts: 1,
      tool_calls: [{ name: "search_flights", args: { origin: "A" }, result: "{}", error: false }] } } }, ...o,
});

function mockApi(h: (url: string, init?: RequestInit) => unknown) {
  const calls: { url: string; init?: RequestInit }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    const out = url === "/api/config" ? CONFIG : h(url, init);
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out ?? {}), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  return calls;
}
beforeEach(() => { window.location.hash = ""; });
afterEach(() => vi.unstubAllGlobals());

test("swarm page shows agent cards from discovery, with breaker state, and can break an agent", async () => {
  const calls = mockApi((u) => (u === "/api/agents" ? [peer("flights"), peer("hotels", { up: false, breaker: "open", failures: 3 })] : {}));
  render(<App />);
  expect(await screen.findByRole("region", { name: "flights" })).toBeInTheDocument();
  expect(screen.getByText("breaker: open")).toBeInTheDocument();
  expect(screen.getByText("unreachable")).toBeInTheDocument();
  await userEvent.click(screen.getAllByRole("button", { name: "down (503)" })[0]);
  await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/flights/chaos" && JSON.parse(c.init!.body as string).mode === "down")).toBe(true));
});

test("starting a run posts the prompt and chosen framework", async () => {
  const calls = mockApi((u, i) => (i?.method === "POST" && u === "/api/runs" ? run({ id: "run-9", status: "running", result: null }) : u === "/api/runs/run-9" ? run({ id: "run-9", status: "running", result: null }) : []));
  window.location.hash = "#/new";
  render(<App />);
  await userEvent.click(await screen.findByLabelText(/PydanticAI/));
  await userEvent.click(screen.getByRole("button", { name: "Run" }));
  await waitFor(() => expect(window.location.hash).toBe("#/runs/run-9"));
  expect(JSON.parse(calls.find((c) => c.url === "/api/runs" && c.init?.method === "POST")!.init!.body as string)).toMatchObject({ framework: "pydanticai" });
});

test("a completed run renders the plan and each agent's result", async () => {
  mockApi((u) => (u === "/api/runs/run-1" ? run() : []));
  window.location.hash = "#/runs/run-1";
  render(<App />);
  expect(await screen.findByRole("heading", { name: "Paris" })).toBeInTheDocument();
  expect(screen.getByText("flight")).toContainHTML("strong");
  expect(screen.getByRole("region", { name: "flights result" })).toHaveTextContent("1 MCP tool calls");
  expect(screen.getByRole("img", { name: "swarm map" })).toBeInTheDocument();
});

test("when an agent asks a question the user's answer is sent as a reply", async () => {
  const waiting = run({ status: "input-required", result: { ...run().result!, answer: "", pending_question: { agent: "flights", question: "Which city are you flying from?" } } });
  const calls = mockApi((u, i) => (u === "/api/runs/run-1/reply" && i?.method === "POST" ? waiting : u === "/api/runs/run-1" ? waiting : []));
  window.location.hash = "#/runs/run-1";
  render(<App />);
  expect(await screen.findByText("Which city are you flying from?")).toBeInTheDocument();
  await userEvent.type(screen.getByLabelText("Your answer"), "Berlin");
  await userEvent.click(screen.getByRole("button", { name: "Answer" }));
  await waitFor(() => expect(JSON.parse(calls.find((c) => c.url.endsWith("/reply"))!.init!.body as string)).toEqual({ text: "Berlin" }));
});

test("comparison page shows both frameworks' summaries and scenarios", async () => {
  const cell = { passed: true, state: "completed", wall_s: 0.3, llm_calls: 2, input_tokens: 0, output_tokens: 0, agents: [], degraded: false, checks: {}, error: null };
  const sum = { passed: 7, total: 7, avg_wall_s: 0.3, llm_calls: 14, input_tokens: 0, output_tokens: 0, cost_usd: 0 };
  mockApi((u) => (u === "/api/compare" ? { running: false, error: null, report: { mode: "offline", created_at: 1, code_lines: { langgraph: 90, pydanticai: 70 },
    summary: { langgraph: sum, pydanticai: { ...sum, avg_wall_s: 0.4 } }, notes: { langgraph: ["fixed pipeline"], pydanticai: ["model decides"] },
    scenarios: [{ scenario: "full-trip", title: "Full trip, all agents", prompt: "Plan", langgraph: cell, pydanticai: { ...cell, passed: false, checks: { agents: false } } }] } } : []));
  window.location.hash = "#/compare";
  render(<App />);
  expect(await screen.findByRole("region", { name: "langgraph" })).toHaveTextContent("7/7");
  expect(screen.getByRole("region", { name: "pydanticai" })).toHaveTextContent("model decides");
  expect(screen.getByText("Full trip, all agents")).toBeInTheDocument();
  expect(screen.getByText("fail")).toBeInTheDocument();
});

test("asks for an API key when the server requires one", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "no" }), { status: 401, headers: { "Content-Type": "application/json" } })));
  render(<App />);
  expect(await screen.findByText(/requires an API key/)).toBeInTheDocument();
});
