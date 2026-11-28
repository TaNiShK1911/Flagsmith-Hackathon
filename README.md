# ⚡ TokenThrottle

> An AI FinOps circuit-breaker agent. When token spend spikes, it finds the culprit segment, proposes a cheaper Flagsmith configuration, computes the savings, and **stops for a human click** before any write.

**Track 02 — AI Agents and Feature Flags**
Toggle Wars: The Flagsmith Experimentation Hackathon

---

## Architecture

```
 demo app (/chat, 127.0.0.1:8000) ── token/cost events ──▶ telemetry store ──▶ AGENT (read-only + propose)
      ▲  reads flags by identity + traits                                            │ proposal.json
      │                                                                              ▼
 Flagsmith Cloud ◀── EXECUTOR (127.0.0.1:8001, .env.executor) ◀── approval dashboard (localhost:3000)
```

**Process isolation:** The main app/agent process (`127.0.0.1:8000`) loads `.env` (read-only `FLAGSMITH_SERVER_KEY`) and never loads `FLAGSMITH_WRITE_API_KEY`. Only the separate executor process (`127.0.0.1:8001`) loads `.env.executor` containing `FLAGSMITH_WRITE_API_KEY`, and it applies only hash-verified, human-approved proposals via the Flagsmith CLI. See [docs/SAFETY.md](docs/SAFETY.md).

## How Flagsmith Is Used

| Feature | How |
|---|---|
| **Remote Config** | Three flags (`llm_model_tier`, `max_agent_steps`, `rag_context_chunks`) control the app's behavior per request |
| **Segments** | `free_tier` segment (trait `plan` equals `free`) gets different flag values via overrides |
| **Identities + Traits** | Every `/chat` call sends the user's identity and `plan` trait to Flagsmith Edge API for segment matching |
| **CLI/API reads** | The agent reads current flag states via `flagsmith flag get <flag> --json --jq` (with Edge API fallback) before building proposals |
| **CLI writes** | The executor verifies `flagsmith flag list --json --environment <env>` and applies approved changes via `flagsmith flag update --segment <id> --environment <env>` |
| **Rollback** | The executor removes segment overrides for every flag in the tier via `flagsmith flag delete <flag> --segment <id> --environment <env>` |

## Quickstart

### Prerequisites
- Python 3.11+
- Node.js 18+
- Flagsmith CLI v2+ installed via:
  ```bash
  curl -fsSL https://get.flagsmith.com | sh
  # or on macOS/Homebrew:
  brew install Flagsmith/tap/flagsmith
  ```
- A [Flagsmith Cloud](https://flagsmith.com) account

### 1. Clone and configure

```bash
git clone https://github.com/TaNiShK1911/Flagsmith-Hackathon.git
cd Flagsmith-Hackathon
cp .env.example .env
cp .env.executor.example .env.executor
# Edit .env (read-only key, segment ID, optional LLM key)
# Edit .env.executor (FLAGSMITH_WRITE_API_KEY, target environment, segment ID)
```

Spend thresholds and allowed environments/flags are configured in [config/policy.yml](config/policy.yml).
For self-hosted Flagsmith only, set `FLAGSMITH_CLI_API_URL` in `.env.executor` (leave empty for Flagsmith Cloud).

### 2. Create Flagsmith flags

In the Flagsmith dashboard:
1. Create an environment (e.g., `staging`)
2. Create these **remote config** flags:
   - `llm_model_tier` (string, default: `frontier`)
   - `max_agent_steps` (integer, default: `10`)
   - `rag_context_chunks` (integer, default: `8`)
3. Create a segment `free_tier` with rule: trait `plan` equals `free`
4. Note the segment ID and add it to `.env` and `.env.executor` as `FLAGSMITH_FREE_TIER_SEGMENT_ID`

### 3. Install and run the backend + executor

```bash
uv venv .venv
.venv\Scripts\activate      # Windows
# source .venv/bin/activate  # macOS/Linux
uv pip install -e ".[dev]"

# Terminal 1: Executor process (holds write key, binds 127.0.0.1:8001)
python -m executor.server

# Terminal 2: Main app + agent process (read-only, binds 127.0.0.1:8000)
python -m app.server
```

### 4. Install and run the dashboard

```bash
cd dashboard
npm install
npm run dev
```

Open http://localhost:3000

### 5. Run tests

```bash
pytest -q
```

## Autonomy Boundary

| Agent Does Alone | Needs a Human Click |
|---|---|
| Monitor spend and detect spikes | Any write to Flagsmith |
| Diagnose the culprit | Any change in production (requires typing `production`) |
| Read flags and segments | Any flag/env not in `config/policy.yml` |
| Compute savings projections | Applying a tier |
| Draft and store proposals | Rollback |

## Honest Limitations

- The spike is simulated and labelled (`source: "simulated"`); real LLM calls are only labelled `"real"` if they succeed without falling back to mock.
- Savings are projections from `config/prices.json` (marked `verified: false` until checked against provider pricing pages) and observed traffic, with stated assumptions.
- The agent reacts after burn begins; it does not predict spikes.
- Flagsmith propagation and SDK caching can delay changes; the app uses remote evaluation for the demo.
- Flagsmith writes verified via `scripts/verify_cli.sh` on `2026-11-28` (see [docs/VERIFIED.md](docs/VERIFIED.md)).
