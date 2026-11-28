# TokenThrottle — Autonomy Boundary & Approval Rules

## Separation of Concerns

TokenThrottle is designed with a strict **separation between read and write operations**:

| Component | Access | Purpose |
|---|---|---|
| **Agent** | Read-only | Monitors spend, diagnoses culprits, proposes changes |
| **Dashboard** | Read-only + user input | Displays data, collects human approval |
| **Executor** | Write access (Flagsmith CLI) | Applies only human-approved proposals |

## What the Agent Does Alone

- ✅ Monitor token spend and detect spikes
- ✅ Diagnose the culprit segment and identity
- ✅ Read current flag values and segments from Flagsmith
- ✅ Simulate projected savings using the price table
- ✅ Draft and store proposals as JSON files

## What Requires a Human Click

- 🛑 Any write to Flagsmith (flag updates, segment overrides)
- 🛑 Any change in a production environment
- 🛑 Any flag or environment not allowed by `policy.yml`
- 🛑 Applying any tier of a proposal
- 🛑 Rolling back a previous change

## Safety Mechanisms

1. **Process isolation**: The agent process never receives the Flagsmith write key (`FLAGSMITH_WRITE_API_KEY`). Only the executor has it.

2. **Hash-bound approval**: Each proposal includes a SHA-256 hash of its contents. The executor verifies the hash before applying any changes, ensuring the proposal wasn't modified after the human reviewed it.

3. **Policy enforcement**: The executor checks `config/policy.yml` before every write:
   - Only allowed environments can be modified
   - Only allowed flags can be changed
   - Production changes require typing the environment name

4. **Audit trail**: Every proposal, approval, write, and rollback is logged to `audit_log.jsonl` with timestamps. Flagsmith's own audit log also records changes.

5. **Rollback**: Every approved change can be rolled back through the dashboard, restoring the original flag values.

## Honest Limitations

- The spike is simulated and labelled; only the flag-driven model degradation is end-to-end real.
- Savings are projections from a price table and observed traffic, with stated assumptions.
- The agent reacts after burn begins; it does not predict spikes.
- Flagsmith propagation and SDK caching can delay changes; the app uses remote evaluation for the demo.
- Scoped Flagsmith API keys (enforcing read-only at the API level) have not been verified; the separation is by process and environment variable only.
