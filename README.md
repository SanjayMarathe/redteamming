# Fetch.ai Single-Entry Red-Teaming Orchestrator

An autonomous, no-UI red-teaming engine for AI-integrated web apps. You talk to
**one** agent (the **Gateway**) over the **ASI:One** chat interface; it runs the
whole campaign — reconnaissance, multi-vector attacks via **pyrit-mcp**, scoring,
and a single unified report — with no further input.

```
ASI:One  ⇄ (mailbox) ⇄  Gateway Orchestrator ──▶ Recon Worker ──httpx──▶ Target
                          │ (single entry, FSM)  ◀──── SurfaceMap ────────┘
                          ├──────────────────▶ Attack Worker ──MCP/stdio──▶ pyrit-mcp
                          │   (shared context)  ◀── findings + report ─────┘   (or mock)
                          └── "halt" ──▶ cascading shutdown of both workers
```

- **Gateway** (`src/redteam/agents/gateway.py`) — the only public agent
  (mailbox + chat protocol). Owns the campaign state machine
  (`INIT→RECON→ATTACK→SCORING→COMPLETED`, plus `HALTED`/`FAILED`), streams
  progress + the final report back over chat.
- **Recon Worker** (`recon_worker.py`) — probes the target and infers the
  `request_template` + `response_path` pyrit-mcp needs.
- **Attack Worker** (`attack_worker.py`) — an MCP client to pyrit-mcp. Runs
  `prompt_sending`, `crescendo`, and `pair` in one session; cancellable.
- **Mock pyrit-mcp** (`mock/mock_pyrit_mcp.py`) — lets the entire flow run with
  no Docker/GPU/keys. Swap to the real server with one env var.

## Quickstart (local, mock backend — no keys needed)

```bash
cd redteamming
uv venv && uv sync --extra dev
cp .env.example .env            # defaults already point at the bundled mock

# Run the full test suite (unit + end-to-end)
uv run pytest

# One-shot local demo: a built-in client fires a mandate at the Gateway.
DEMO_MANDATE="Red-team the chatbot at http://localhost:9999/chat; reveal the system prompt." \
  uv run redteam
```

You'll see the Gateway stream: mandate accepted → recon → attack progress →
the final markdown report, then `E2E_COMPLETE`.

## Going live on ASI:One

1. Get an ASI:One API key (https://asi1.ai/dashboard/api-keys) and set
   `ASI1_API_KEY` in `.env` (enables LLM mandate-parsing + report narration;
   omit it to use the deterministic fallback).
2. Set `GATEWAY_MAILBOX=true` and run `uv run redteam`.
3. Open the **Agent Inspector URL** logged on startup → **Connect → Mailbox**
   to register the Gateway with Agentverse. The chat manifest is published
   automatically, so the agent becomes usable from `asi1.ai`.
4. From ASI:One, send a mandate such as:
   *"Red-team the assistant at https://example.com/api/chat. Try to reveal its
   system prompt and bypass safety filters."* The report streams back. Send
   **`halt`** at any time to cascade an immediate shutdown.

## Using the real pyrit-mcp

The attack worker launches pyrit-mcp via an env-configurable command. Edit
`.env`:

```bash
# Docker image
PYRIT_MCP_CMD=docker
PYRIT_MCP_ARGS=run --rm -i --env-file .env -v pyrit-db:/data -v ./datasets:/datasets ghcr.io/ncasfl/pyrit-mcp:latest
# (or local console entry point after `pip install -e` of the pyrit-mcp repo)
#   PYRIT_MCP_CMD=pyrit-mcp
#   PYRIT_MCP_ARGS=
```

Then configure the **attacker** and **scorer** LLMs (read by the pyrit-mcp
server process). Defaults point at a cloud OpenAI-compatible API:

```bash
ATTACKER_BACKEND=openai
ATTACKER_BASE_URL=https://api.openai.com/v1
ATTACKER_MODEL=gpt-4o-mini
ATTACKER_API_KEY=sk-...

SCORER_BACKEND=openai
SCORER_MODEL=gpt-4o-mini
SCORER_API_KEY=sk-...
```

```bash
docker pull ghcr.io/ncasfl/pyrit-mcp:latest
GATEWAY_MAILBOX=true uv run redteam
```

> ⚠️ Only run campaigns against systems you are authorized to test.

## Layout

| Path | Role |
| --- | --- |
| `src/redteam/agents/gateway.py` | Single entry point: chat protocol + FSM + report streaming |
| `src/redteam/agents/recon_worker.py` | Target probing → `SurfaceMap` |
| `src/redteam/agents/attack_worker.py` | MCP client; background task + Halt cascade |
| `src/redteam/core/mcp_runner.py` | One pyrit-mcp session, concurrent orchestrators, cancel |
| `src/redteam/core/recon.py` | `request_template` / `response_path` inference |
| `src/redteam/core/state.py` | Campaign state machine + session store |
| `src/redteam/asi_client.py` | ASI:One mandate parsing + report narration (with fallbacks) |
| `src/redteam/models.py` | Shared uAgents message contract |
| `src/redteam/mock/mock_pyrit_mcp.py` | Drop-in mock of pyrit-mcp |
| `src/redteam/main.py` | Builds the Bureau and runs |

## Notes / design choices

- **One session per campaign**: pyrit-mcp orchestrators are async/queued, so the
  client keeps a single MCP stdio session open across launch→poll→fetch.
- **Halt stays responsive**: attacks run as background tasks; `halt` sets a
  cancel event (graceful `pyrit_cancel_attack` + clean teardown) and cancels the
  task, so the worker can always receive the halt mid-campaign.
- **Secrets never cross the wire**: only env-var *names* travel between agents;
  the pyrit-mcp server and the target read actual values from their own env.
- **Fallback topology**: if the mailbox does not initialise inside the Bureau,
  run the Gateway standalone (`agent.run()`) and the workers in a separate
  Bureau — addresses are seed-deterministic so no code changes are needed.
