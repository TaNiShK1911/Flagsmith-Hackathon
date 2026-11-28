# TokenThrottle — Autonomy Boundary & Approval Rules

## Process Separation

TokenThrottle separates read/propose from write/apply across two local processes:

| Process | Bind | Env File | Access | Purpose |
|---|---|---|---|---|
| **App + Agent** (`app.server`) | `127.0.0.1:8000` | `.env` | Read-only (`FLAGSMITH_SERVER_KEY`) | Serves `/chat`, collects telemetry, diagnoses spikes, drafts proposals |
| **Executor** (`executor.server`) | `127.0.0.1:8001` | `.env.executor` | Write (`FLAGSMITH_WRITE_API_KEY`) | Validates hash/policy and runs Flagsmith CLI writes/rollbacks |

CORS on both servers is restricted to `http://localhost:3000` (and `http://127.0.0.1:3000`).

## What the Agent Does Alone

- Monitor token spend and detect spikes against `config/policy.yml`
- Diagnose the culprit segment and top identity
- Read current flag values from Flagsmith (CLI `flagsmith flag get` or Edge API fallback; aborts with no proposal if unreadable)
- Compute projected savings using `config/prices.json`
- Draft and store proposals as JSON files with a SHA-256 hash

## What Requires a Human Click

- Any write to Flagsmith (flag updates, segment overrides)
- Any change in `production` (requires typing `production` to confirm)
- Any flag or environment allowed by `config/policy.yml` (disallowed ones are blocked)
- Applying any tier of a proposal
- Rolling back a previous or partially-failed change

## Safety Mechanisms

1. **Process & credential isolation**: `app/shared.py` does not load `FLAGSMITH_WRITE_API_KEY`. Only `executor/server.py` loads `.env.executor` and passes `FLAGSMITH_API_KEY` into the CLI subprocess environment (stripping the app's Edge API URL).
2. **Hash-bound approval**: Each proposal includes a SHA-256 hash of its contents. The executor verifies the hash before applying any changes.
3. **Policy enforcement**: `executor/core.py` enforces `allowed_environments`, `allowed_flags`, and `production_confirm` from `config/policy.yml`, and ensures the CLI `--environment` matches the proposal's `env`.
4. **Pre-write read & fail-fast**: Before any write, the executor runs `flagsmith flag list --json --environment <env>`. On any CLI failure, it stops immediately, leaves the proposal unapproved (or `failed` if earlier flags succeeded so rollback stays available), and logs `flag_update_failed`.
5. **Audit trail & rollback**: Proposals, updates, failures, and rollbacks are appended to `audit_log.jsonl`. Rollback deletes segment overrides for every flag in the applied tier.

## Honest Limitations

- The spike is simulated and labelled (`source: "simulated"`); if a real LLM call fails and falls back to mock, `source` is `"simulated"` with `fallback_reason`.
- Savings are projections from `config/prices.json` (`verified: false` until manually verified) and observed traffic, with stated assumptions.
- The agent reacts after burn begins; it does not predict spikes.
- Flagsmith propagation and SDK caching can delay changes; the app uses remote evaluation for the demo.
- Scoped Flagsmith API keys (enforcing read-only at the Flagsmith API level) are not assumed; isolation is enforced by separate OS processes and `.env` vs `.env.executor`.
