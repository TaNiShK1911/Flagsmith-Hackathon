# ⚡ TokenThrottle

> An AI FinOps circuit-breaker agent. When token spend spikes, it finds the culprit segment, proposes a cheaper Flagsmith configuration, computes the savings, and **stops for a human click** before any write.

**Track 02 — AI Agents and Feature Flags**
Toggle Wars: The Flagsmith Experimentation Hackathon

---

## Architecture

```
 demo app (/chat) ── token/cost events ──▶ telemetry store ──▶ AGENT (read-only + propose)
      ▲  reads flags by identity + traits                           │ proposal.json
      │                                                             ▼
 Flagsmith Cloud ◀── EXECUTOR (holds write key) ◀── approval dashboard (human clicks)
```

**Safety design:** the agent process never receives the write key. Only the executor has it, and it applies exactly the proposal the human approved. See [docs/SAFETY.md](docs/SAFETY.md) for the full autonomy boundary.

## How Flagsmith Is Used

| Feature | How |
|---|---|
| **Remote Config** | Three flags (`llm_model_tier`, `max_agent_steps`, `rag_context_chunks`) control the app's behavior per request |
| **Segments** | `free_tier` segment (trait `plan` equals `free`) gets different flag values via overrides |
| **Identities + Traits** | Every API call sends the user's identity and `plan` trait to Flagsmith for segment matching |
| **CLI/API reads** | The agent reads current flag states to build proposals |
| **CLI writes** | The executor applies approved changes via `flagsmith flag update --segment <id>` |
| **Segment Overrides** | The circuit breaker works by applying a segment override (e.g., `llm_model_tier=mini` for `free_tier`) |

## Quickstart

### Prerequisites
- Python 3.11+
- Node.js 18+
- A [Flagsmith Cloud](https://flagsmith.com) account

### 1. Clone and configure

```bash
git clone <repo-url>
cd tokenthrottle
cp .env.example .env
# Edit .env with your Flagsmith keys
```

### 2. Create Flagsmith flags

In the Flagsmith dashboard:

1. Create an environment (e.g., `staging`)
2. Create these **remote config** flags:
   - `llm_model_tier` (string, default: `frontier`)
   - `max_agent_steps` (integer, default: `10`)
   - `rag_context_chunks` (integer, default: `8`)
3. Create a segment `free_tier` with rule: trait `plan` equals `free`
4. Note the segment ID and add it to `.env` as `FLAGSMITH_FREE_TIER_SEGMENT_ID`

### 3. Install and run the backend

```bash
# Create venv and install
uv venv .venv
.venv\Scripts\activate      # Windows
# source .venv/bin/activate  # macOS/Linux
uv pip install -e .

# Start the server (with agent loop)
uvicorn app.server:app --reload --port 8000
```

### 4. Install and run the dashboard

```bash
cd dashboard
npm install
npm run dev
```

Open http://localhost:3000

### 5. Run the demo

1. Open the dashboard at http://localhost:3000
2. Click **⚡ Simulate Runaway Loop** — this sends requests as a free-tier bot at frontier prices
3. Watch the burn gauge go red
4. The agent detects the spike and creates a proposal
5. Review the proposal: old-vs-new values and computed $/hr savings
6. Click **Approve Tier 1** (or Tier 2)
7. The executor runs `flagsmith flag update` to apply the segment override
8. Watch the burn rate flatten as subsequent requests use the cheaper model
9. Click **↩️ Rollback** to restore the original values

## Project Structure

```
tokenthrottle/
├── README.md              # This file
├── .env.example           # Environment template (never commit real keys)
├── config/
│   ├── prices.json        # Model prices with date and source note
│   └── policy.yml         # Allowed envs/flags, thresholds
├── app/
│   ├── server.py          # FastAPI: /chat, /simulate, dashboard API
│   ├── shared.py          # Config, utilities, pricing math
│   ├── telemetry.py       # In-memory + JSONL telemetry store
│   └── flagsmith_client.py# Flagsmith SDK/API integration
├── agent/
│   └── core.py            # Detect, diagnose, propose (NO write access)
├── executor/
│   └── core.py            # Apply approved proposals via CLI (WRITE access)
├── dashboard/             # React + Vite approval UI
├── scripts/
│   └── smoke_test.py      # End-to-end smoke test
└── docs/
    ├── SAFETY.md           # Autonomy boundary and approval rules
    └── VERIFIED.md         # First-hour verification results
```

## Autonomy Boundary

| Agent Does Alone | Needs a Human Click |
|---|---|
| Monitor spend and detect spikes | Any write to Flagsmith |
| Diagnose the culprit | Any change in production |
| Read flags and segments | Any flag/env not in `policy.yml` |
| Simulate savings | Applying a tier |
| Draft and store proposals | Rollback |

## Honest Limitations

- The spike is simulated and labelled; only the flag-driven model degradation is end-to-end real.
- Savings are projections from a price table and observed traffic, with stated assumptions.
- The agent reacts after burn begins; it does not predict spikes.
- Flagsmith propagation and SDK caching can delay changes; the app uses remote evaluation for the demo.

## Tech Stack

- **Backend:** Python + FastAPI + Uvicorn
- **Frontend:** React + Vite
- **Feature Flags:** Flagsmith Cloud (SDK + CLI)
- **LLM:** OpenAI-compatible API (mock mode available)

## License

MIT
