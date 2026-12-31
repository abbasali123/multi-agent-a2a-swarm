export type AgentState = "pending" | "working" | "completed" | "input-required" | "failed" | "skipped" | "unavailable";
export type RunStatus = "running" | "completed" | "input-required" | "failed";
export type Framework = "langgraph" | "pydanticai";

export interface Skill { id: string; name: string; description: string; tags: string[]; examples: string[] }
export interface Card { name: string; description: string; url: string; version: string; protocolVersion: string; capabilities: { streaming: boolean }; skills: Skill[] }
export interface Peer { name: string | null; url: string; up: boolean; error: string | null; breaker: "closed" | "open" | "half-open"; failures: number; calls: number; card: Card | null }

export interface ToolCall { name: string; args: Record<string, unknown>; result: string; error: boolean }
export interface AgentResult {
  agent: string; state: AgentState; task_id: string | null; request: string; text: string; error: string | null;
  duration_s: number | null; attempts: number; tool_calls: ToolCall[];
}
export interface RunResult {
  answer: string; brief: Record<string, unknown>; selected: string[]; results: Record<string, AgentResult>; degraded: boolean;
  pending_question: { agent: string; question: string } | null; llm_calls: number; input_tokens: number; output_tokens: number;
}
export interface RunEvent { seq: number; t: number; kind: string; message: string; agent: string | null; data: Record<string, unknown> }
export interface Run {
  id: string; prompt: string; framework: Framework; status: RunStatus; created_at: number; finished_at: number | null;
  result: RunResult | null; events: RunEvent[] | number; error: string | null;
}
export interface AppConfig { model: string; peer_timeout_s: number; peer_retries: number; breaker_threshold: number; breaker_cooldown_s: number; frameworks: Framework[] }

export interface Check { [k: string]: boolean }
export interface Cell { passed: boolean; state: string; wall_s: number; llm_calls: number; input_tokens: number; output_tokens: number; agents: string[]; degraded: boolean; checks: Check; error: string | null }
export interface ScenarioRow { scenario: string; title: string; prompt: string; langgraph: Cell; pydanticai: Cell }
export interface Summary { passed: number; total: number; avg_wall_s: number; llm_calls: number; input_tokens: number; output_tokens: number; cost_usd: number }
export interface Report {
  mode: string; scenarios: ScenarioRow[]; summary: Record<Framework, Summary>; code_lines: Record<string, number>; notes: Record<Framework, string[]>; created_at: number;
}
export interface CompareState { report: Report | null; running: boolean; error: string | null }
