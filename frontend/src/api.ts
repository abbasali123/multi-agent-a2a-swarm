import type { AppConfig, CompareState, Framework, Peer, Run } from "./types";

const KEY = "swarm.apiKey";
export const getApiKey = (): string => localStorage.getItem(KEY) ?? "";
export const setApiKey = (v: string): void => {
  if (v) localStorage.setItem(KEY, v);
  else localStorage.removeItem(KEY);
};

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const key = getApiKey();
  if (key) headers["X-API-Key"] = key;
  const res = await fetch(`/api${path}`, { ...init, headers: { ...headers, ...init.headers } });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}
const post = <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });

export const streamUrl = (id: string, after = 0): string => {
  const key = getApiKey();
  return `/api/runs/${id}/stream?after=${after}${key ? `&api_key=${encodeURIComponent(key)}` : ""}`;
};

export const api = {
  config: () => request<AppConfig>("/config"),
  agents: () => request<Peer[]>("/agents"),
  refresh: () => post<Peer[]>("/agents/refresh"),
  chaos: (name: string, mode: string) => post<unknown>(`/agents/${name}/chaos`, { mode, delay_s: 8 }),
  runs: () => request<Run[]>("/runs"),
  run: (id: string) => request<Run>(`/runs/${id}`),
  start: (prompt: string, framework: Framework) => post<Run>("/runs", { prompt, framework }),
  reply: (id: string, text: string) => post<Run>(`/runs/${id}/reply`, { text }),
  compare: () => request<CompareState>("/compare"),
  runCompare: () => post<{ started: boolean }>("/compare/run"),
};
