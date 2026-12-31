import type { AgentState } from "../types";

const COLOR: Record<AgentState, string> = {
  pending: "#c7cad6", working: "#2563eb", completed: "#16a34a", "input-required": "#d97706", failed: "#dc2626", skipped: "#c7cad6", unavailable: "#dc2626",
};

/** Supervisor on the left, one node per agent on the right, edges coloured by what that A2A task is doing. */
export function SwarmMap({ agents, framework }: { agents: Record<string, AgentState>; framework?: string }) {
  const names = Object.keys(agents);
  const h = Math.max(150, names.length * 70 + 30);
  const cy = h / 2;
  return (
    <svg viewBox={`0 0 520 ${h}`} role="img" aria-label="swarm map" className="swarmmap">
      <g>
        <rect x="14" y={cy - 30} width="140" height="60" rx="12" fill="#eef0ff" stroke="#4f46e5" />
        <text x="84" y={cy - 4} textAnchor="middle" fontWeight="700" fontSize="13" fill="#3730a3">Supervisor</text>
        <text x="84" y={cy + 14} textAnchor="middle" fontSize="11" fill="#6b7280">{framework ?? "A2A client"}</text>
      </g>
      {names.map((n, i) => {
        const y = 40 + i * 70;
        const c = COLOR[agents[n]];
        return (
          <g key={n}>
            <path d={`M154 ${cy} C 250 ${cy}, 250 ${y}, 340 ${y}`} stroke={c} strokeWidth="2.5" fill="none" strokeDasharray={agents[n] === "working" ? "6 5" : undefined}>
              {agents[n] === "working" && <animate attributeName="stroke-dashoffset" from="22" to="0" dur="0.8s" repeatCount="indefinite" />}
            </path>
            <rect x="340" y={y - 24} width="166" height="48" rx="10" fill="#fff" stroke={c} strokeWidth="2" />
            <text x="423" y={y - 3} textAnchor="middle" fontWeight="600" fontSize="13">{n}</text>
            <text x="423" y={y + 14} textAnchor="middle" fontSize="11" fill={c}>{agents[n]}</text>
          </g>
        );
      })}
    </svg>
  );
}
