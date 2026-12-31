# Multi-Agent A2A Swarm

Independent agent services that **discover** each other through [A2A](https://a2a-protocol.org) agent cards and **delegate** work over A2A tasks. A supervisor plans a trip by searching the agents' skills, calling the right ones in parallel, handing questions back to the user, and degrading gracefully when a peer is down. The same scenario is built **twice**, in **LangGraph** and **PydanticAI**, with a measured comparison between them.

- **4 agent services** (flights, hotels, activities, currency), each its own process with its own A2A card, its own **MCP tool server** and its own LangGraph ReAct loop.
- **Supervisor** (FastAPI) with peer discovery, tool search, parallel delegation, handoffs, retries, timeouts and a per-peer circuit breaker.
- **React + Vite + TypeScript UI** that draws the swarm live: who was picked, who is working, who needs input, who failed.
- **Framework comparison** over 7 scenarios: pass/fail, time, model calls, tokens, cost and code size.

## Screenshots

| | |
|---|---|
| ![The swarm](docs/screenshots/01-swarm.png) **The swarm**: agents discovered from their cards, with fault injection | ![Completed run](docs/screenshots/02-run-completed.png) **A completed run** with the delegation graph and event log |
| ![Input required](docs/screenshots/03-input-required.png) **Handoff**: the flights agent asks the user a question | ![Peer down](docs/screenshots/04-peer-down.png) **Peer failure**: flights is down, the plan is delivered degraded |
| ![History](docs/screenshots/05-history.png) **Run history** | ![Compare](docs/screenshots/06-compare.png) **Framework comparison** |

![Ask the swarm](docs/screenshots/07-new-run.png)

## Architecture

```mermaid
flowchart LR
  UI[React UI] -->|HTTP + SSE| SUP
  subgraph SUP[Supervisor :8000]
    direction TB
    REG[Peer registry<br/>discovery, retries,<br/>timeouts, breaker]
    TS[Tool search<br/>over agent skills]
    LG[LangGraph<br/>supervisor]
    PAI[PydanticAI<br/>supervisor]
    LG --- REG
    PAI --- REG
    REG --- TS
  end
  SUP -->|A2A message/send, message/stream| F[flights :9101]
  SUP -->|A2A| H[hotels :9102]
  SUP -->|A2A| A[activities :9103]
  SUP -->|A2A| C[currency :9104]
  F --- FM[(MCP tools)]
  H --- HM[(MCP tools)]
  A --- AM[(MCP tools)]
  C --- CM[(MCP tools)]
```

Supervisor flow for one run:

```mermaid
flowchart TD
  P[Parse request into a brief] --> D[Discover agents<br/>read /.well-known/agent-card.json]
  D --> S[Tool search ranks skills]
  S --> X[Delegate in parallel<br/>asyncio.gather over A2A tasks]
  X -->|completed| M[Merge and budget check]
  X -->|input-required| Q[Ask the user]
  Q -->|reply goes to the same A2A task| X
  X -->|unavailable / failed| G[Mark degraded, say what is missing]
  G --> M
  M --> W[Write the plan]
```

## A2A

Each agent implements the A2A v0.3.0 JSON-RPC subset the supervisor needs:

| Piece | Details |
|---|---|
| Agent card | `/.well-known/agent-card.json` (and legacy `agent.json`), camelCase on the wire: name, description, url, version, capabilities (`streaming`), skills with tags and examples |
| Methods | `message/send` (blocking by default), `message/stream` (SSE of JSON-RPC frames: task, status updates, artifact updates, final), `tasks/get` (with `historyLength`), `tasks/cancel` |
| Task states | `submitted`, `working`, `input-required`, `completed`, `canceled`, `failed`, `rejected` |
| Errors | `-32700` parse, `-32600` invalid request, `-32601` method not found, `-32602` invalid params, `-32603` internal, `-32001` task not found, `-32002` task not cancelable |
| Multi-turn | A task in `input-required` accepts a follow-up message carrying its `taskId`; that is how handoffs work |

Not implemented: push notifications and card security schemes.

## MCP tools per agent

Every agent owns a FastMCP server (for example flights: `search_flights`, `get_baggage_rules`). Its LangGraph ReAct loop consumes those tools through `langchain-mcp-adapters` over an in-memory MCP session. The same tools are also mounted over streamable HTTP at `/tools/mcp` on each agent, so other MCP clients can use them. **Parallel tool calls** happen when the model emits several calls in one message and `ToolNode` runs them concurrently; the UI shows these under each agent result.

## Tool search

The supervisor does not hard-code who to call. It indexes every discovered skill (name, description, tags, examples) with a BM25-style ranker and a stop-word list, then picks agents for the request. Rules on top: a full-trip request selects flights, hotels and activities; currency is added only for a full trip with a budget in a currency other than the destination's; otherwise the destination's agents are the default. A request nothing matches (for example "What is the meaning of life?") reaches no agent and gets a plain answer.

## Handoff

When an agent needs something it cannot infer (for example the flights agent asking where you are flying from), its task enters `input-required`. The supervisor pauses the run and shows the question. Your answer is sent **to that same task** (`taskId`), the agent finishes, and the plan is completed from all results.

## Failure handling

| Failure | Behaviour |
|---|---|
| Peer returns 503 / refuses | One retry, then marked `unavailable`; the plan is delivered with a "Not available" section |
| Peer too slow | `asyncio.timeout` per call (default 20 s), a best-effort `tasks/cancel`, then as above |
| Task fails | Marked `failed` with the agent's error |
| Repeated failures | Circuit breaker per peer: closed, open after 3 consecutive failures, half-open after a cooldown |
| Peer starts late | Background re-discovery every 15 s |

Numbers in the plan (hotel totals, budget check) are computed in code from the agents' structured tool results, not written by the model.

Each agent has `POST /_admin/chaos` with modes `none`, `down`, `slow`, `error` so you can break it on purpose; the UI exposes these as buttons on the swarm page.

## Two frameworks, one scenario

Both supervisors share the registry, delegation, estimate and assembly code and differ in how control flows.

| | LangGraph | PydanticAI |
|---|---|---|
| Control flow | Fixed pipeline as a state graph: parse, discover, select, delegate, synthesize | The model drives: it sees the top-ranked skills and calls agents as tools, run concurrently |
| Which agents run | Tool search plus rules, so repeatable | Model's choice from an allow-list |
| Code (supervisor file) | 117 lines | 160 lines |
| Adding a step | Add a node and an edge | Add a tool or instruction |

Result over 7 scenarios with real `gpt-4o-mini` (full trip, single agent, currency, handoff, peer down, slow peer, nothing matches):

| | Passed | Avg time | Model calls | Tokens | Cost |
|---|---|---|---|---|---|
| LangGraph | **7/7** | 11.6 s | 13 | 3,752 | $0.0009 |
| PydanticAI | **4/7** | 15.6 s | 21 | 8,561 | $0.0020 |

PydanticAI failed full-trip, peer-down and slow-peer because the model decided not to call the currency agent. Nothing crashed; the chosen set of agents differed from what the scenario expects. That is the real trade-off: the model-driven supervisor is less code and more flexible, the graph is cheaper, faster and repeatable. With the offline rule-based models both pass all scenarios deterministically, which is what the test suite uses. Run `swarm compare` or the Compare page to reproduce; the report is also available as markdown from `GET /api/compare`.

## Run it

### Docker (agents + supervisor + UI)

```bash
cp .env.example .env        # add OPENAI_API_KEY for real model calls
docker compose up -d --build
open http://localhost:3000
```

Services: `agent-flights`, `agent-hotels`, `agent-activities`, `agent-currency`, `supervisor`, `web` (nginx, proxies `/api`). One image runs every Python service.

### Local

```bash
uv venv --python 3.12 && uv pip install -e ".[dev]"
swarm agent flights &  swarm agent hotels &  swarm agent activities &  swarm agent currency &
swarm supervisor                      # API on :8000
npm --prefix frontend ci && npm --prefix frontend run dev    # UI on :5173
swarm compare                         # print the framework comparison
```

With no `OPENAI_API_KEY` (or `DEMO_MODE=true`) the agents and supervisors use deterministic rule-based models.

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | empty | Enables real model calls |
| `LLM_MODEL` | `gpt-4o-mini` | Chat model |
| `DEMO_MODE` | `false` | Force the rule-based models |
| `AGENT_URLS` | `localhost:9101-9104` | Peers to discover |
| `PEER_TIMEOUT_S` | `20` | Per-call timeout |
| `PEER_RETRIES` | `1` | Retries before a peer is `unavailable` |
| `BREAKER_THRESHOLD` / `BREAKER_COOLDOWN_S` | `3` / `30` | Circuit breaker |
| `MAX_AGENTS_PER_RUN` | `4` | Cap on delegation |
| `DB_PATH` | `data/swarm.db` | SQLite run store |
| `API_KEY` | empty | If set, requests need `X-API-Key` (or `?api_key=` for SSE) |
| `CORS_ORIGINS` | localhost | Allowed origins |

## Supervisor API

| Endpoint | Purpose |
|---|---|
| `GET /api/health`, `GET /api/config` | Liveness and settings |
| `GET /api/agents`, `POST /api/agents/refresh` | Discovered agents, breaker state; re-discover |
| `POST /api/agents/{name}/chaos` | Inject `down`, `slow`, `error` |
| `POST /api/runs` | Start a run (`framework`: `langgraph` or `pydanticai`) |
| `GET /api/runs`, `GET /api/runs/{id}` | History and detail |
| `POST /api/runs/{id}/reply` | Answer an `input-required` question |
| `GET /api/runs/{id}/stream` | SSE of run events |
| `GET /api/compare`, `POST /api/compare/run` | Last report; run the comparison |

## Tests

```bash
pytest -q                  # 49 backend tests
npm --prefix frontend test # 8 frontend tests
make lint
```

- **A2A contract tests** (11): card shape, camelCase wire format, every JSON-RPC method, state transitions, error codes, `input-required` continuation, streaming frames.
- **Agents**: MCP tools, parallel tool calls, trip derivation, chaos modes.
- **Supervisor**: tool search ranking, handoff routing, peer down, slow peer with cancel, circuit breaker, both frameworks.
- **API**: runs, SSE, reply, compare (a full offline comparison of both frameworks).

Tests never call paid APIs; they run the whole swarm in-process over ASGI transports.

## Layout

```
src/swarm/
  a2a/          models, server, client (JSON-RPC, SSE)
  agents/       data, MCP tool servers, ReAct graph, service, specs
  supervisor/   registry, toolsearch, common, lg.py, pai.py, runs, api
  compare.py    scenarios and report
  cli.py        swarm agent|supervisor|compare
frontend/       React + Vite + TypeScript UI
tests/          contract, agent, supervisor and API tests
docker-compose.yml  Dockerfile  Makefile  .github/workflows/ci.yml
```
