"""
TokenThrottle Agent — detect, diagnose, propose.

This module has NO write access to Flagsmith. It only reads flags,
analyzes telemetry, and writes proposal files.
"""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone

import httpx

from app.shared import (
    FLAGSMITH_API_URL,
    FLAGSMITH_ENV,
    FLAGSMITH_SEGMENT_ID,
    FLAGSMITH_SERVER_KEY,
    PROPOSALS_DIR,
    audit,
    compute_cost,
    get_model_for_tier,
    load_policy,
    load_prices,
    new_proposal_id,
    proposal_hash,
)
from app.telemetry import get_recent_events, get_spend_summary

REQUIRED_FLAGS = ("llm_model_tier", "max_agent_steps", "rag_context_chunks")


class FlagReadError(Exception):
    """Raised when current Flagsmith state cannot be read from CLI or API."""


def read_current_flags(segment_id: str | None = None, env: str | None = None) -> tuple[dict[str, str], str]:
    """
    Read current values for the three TokenThrottle flags from Flagsmith.
    Tries `flagsmith flag get <flag> --json --jq .feature_state_value` first;
    falls back to the Edge API `/flags/` endpoint.

    Returns (flag_values_dict, read_source) where read_source is "cli" or "api".
    Raises FlagReadError if neither CLI nor API can read all required flags.
    """
    target_env = env or FLAGSMITH_ENV
    cli_errors: list[str] = []
    cli_values: dict[str, str] = {}

    # 1. Try Flagsmith CLI (`flagsmith flag get <flag> --json --jq .value`)
    project = os.getenv("FLAGSMITH_PROJECT", "").strip()
    for flag in REQUIRED_FLAGS:
        cmd = ["flagsmith", "flag", "get", flag, "--json", "--jq", ".value", "--no-input"]
        if target_env:
            cmd.extend(["--environment", target_env])
        if project:
            cmd.extend(["--project", project])
        if segment_id and segment_id != "<segment_id>":
            cmd.extend(["--segment", str(segment_id)])
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if res.returncode == 0 and res.stdout.strip():
                raw = res.stdout.strip()
                try:
                    val = json.loads(raw)
                except json.JSONDecodeError:
                    val = raw.strip('"')
                if val is not None and str(val) != "null":
                    cli_values[flag] = str(val)
                    continue
            cli_errors.append(f"{flag}: {res.stderr.strip() or res.stdout.strip() or f'exit {res.returncode}'}")
        except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
            cli_errors.append(f"{flag}: {exc}")
            break

    if len(cli_values) == len(REQUIRED_FLAGS):
        return cli_values, "cli"

    # 2. Fallback to Edge API read
    if not FLAGSMITH_SERVER_KEY or FLAGSMITH_SERVER_KEY == "ser.xxxxxxxxxxxxxxxxxxxxxxxxxxxxx":
        raise FlagReadError(
            "Cannot read current Flagsmith state: CLI failed "
            f"({'; '.join(cli_errors)}) and FLAGSMITH_SERVER_KEY is not configured."
        )

    try:
        with httpx.Client(timeout=10) as client:
            resp = client.get(
                f"{FLAGSMITH_API_URL}flags/",
                headers={"X-Environment-Key": FLAGSMITH_SERVER_KEY},
            )
            resp.raise_for_status()
            data = resp.json()
    except Exception as exc:
        raise FlagReadError(
            f"Cannot read current Flagsmith state via CLI ({'; '.join(cli_errors)}) or Edge API ({exc})."
        ) from exc

    api_values: dict[str, str] = {}
    for item in data:
        name = item.get("feature", {}).get("name", "")
        if name in REQUIRED_FLAGS:
            val = item.get("feature_state_value")
            if val is not None:
                api_values[name] = str(val)

    missing = [f for f in REQUIRED_FLAGS if f not in api_values]
    if missing:
        raise FlagReadError(
            f"Flagsmith API response missing required flag(s): {', '.join(missing)}"
        )

    return api_values, "api"


def run_agent_cycle() -> dict | None:
    """
    One cycle: detect spike -> diagnose culprit -> read flags -> propose changes.
    Returns the proposal dict if one was created, {"error": ...} if flag read failed,
    or None if no action is needed.
    """
    policy = load_policy()
    thresholds = policy.get("thresholds", {})
    window = thresholds.get("window_seconds", 60)
    threshold = thresholds.get("spend_usd_per_hr", 50)
    culprit_share_min = thresholds.get("culprit_share", 0.5)

    # --- DETECT ---
    summary = get_spend_summary(window)
    cost_per_hr = summary["cost_per_hr_usd"]

    if cost_per_hr < threshold:
        return None

    # --- DIAGNOSE ---
    by_segment = summary.get("by_segment", {})
    total_cost = summary.get("total_cost_usd", 0)
    if total_cost == 0:
        return None

    culprit_segment = None
    culprit_share = 0.0
    for seg, cost in by_segment.items():
        share = cost / total_cost
        if share >= culprit_share_min:
            culprit_segment = seg
            culprit_share = share
            break

    if not culprit_segment:
        if by_segment:
            culprit_segment = max(by_segment, key=by_segment.get)
            culprit_share = by_segment[culprit_segment] / total_cost
        else:
            return None

    by_identity = summary.get("by_identity", {})
    top_identity = max(by_identity, key=by_identity.get) if by_identity else "unknown"
    top_identity_share = by_identity.get(top_identity, 0) / total_cost if total_cost > 0 else 0

    existing = _get_pending_proposals()
    if existing:
        return None

    # --- READ CURRENT FLAG STATE (never guess) ---
    segment_id = FLAGSMITH_SEGMENT_ID
    try:
        current_flags, read_source = read_current_flags(segment_id=segment_id, env=FLAGSMITH_ENV)
    except FlagReadError as exc:
        err_msg = str(exc)
        audit("flag_read_failed", {"error": err_msg, "env": FLAGSMITH_ENV})
        return {"error": err_msg}

    # --- PROPOSE ---
    prices = load_prices()
    frontier_model = get_model_for_tier("frontier")
    mini_model = get_model_for_tier("mini")

    events = get_recent_events(window)
    segment_events = [e for e in events if e.get("segment") == culprit_segment] or events

    avg_in = sum(e.get("in_tokens", 0) for e in segment_events) / len(segment_events)
    avg_out = sum(e.get("out_tokens", 0) for e in segment_events) / len(segment_events)
    avg_steps = sum(e.get("steps", 0) for e in segment_events) / len(segment_events)
    avg_chunks = sum(e.get("chunks", 0) for e in segment_events) / len(segment_events)
    request_rate_per_hr = len(segment_events) * (3600 / window)

    frontier_cost_per_req = compute_cost(frontier_model, int(avg_in), int(avg_out))
    mini_cost_per_req = compute_cost(mini_model, int(avg_in), int(avg_out))
    tier1_savings_per_hr = (frontier_cost_per_req - mini_cost_per_req) * request_rate_per_hr

    tier2_step_cap = 3
    tier2_chunk_cap = 3
    step_ratio = min(tier2_step_cap, avg_steps) / max(avg_steps, 1)
    chunk_ratio = min(tier2_chunk_cap, avg_chunks) / max(avg_chunks, 1)
    combined_ratio = (step_ratio + chunk_ratio) / 2
    tier2_mini_cost_per_req = mini_cost_per_req * combined_ratio
    tier2_savings_per_hr = (frontier_cost_per_req - tier2_mini_cost_per_req) * request_rate_per_hr

    seg_display = segment_id or "<segment_id>"
    tier1_changes = [
        {"flag": "llm_model_tier", "old": current_flags["llm_model_tier"], "new": "mini"},
    ]
    tier2_changes = [
        {"flag": "llm_model_tier", "old": current_flags["llm_model_tier"], "new": "mini"},
        {"flag": "max_agent_steps", "old": current_flags["max_agent_steps"], "new": str(tier2_step_cap)},
        {"flag": "rag_context_chunks", "old": current_flags["rag_context_chunks"], "new": str(tier2_chunk_cap)},
    ]
    rollback_cmds = [
        f"flagsmith flag delete {c['flag']} --segment {seg_display} --environment {FLAGSMITH_ENV}"
        for c in tier2_changes
    ]

    proposal = {
        "id": new_proposal_id(),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "env": FLAGSMITH_ENV,
        "read_source": read_source,
        "target_segment": culprit_segment,
        "culprit": {
            "segment": culprit_segment,
            "share_of_spend": round(culprit_share, 3),
            "top_identity": top_identity,
            "top_identity_share": round(top_identity_share, 3),
        },
        "spend_snapshot": {
            "cost_per_hr_usd": cost_per_hr,
            "threshold_usd_hr": threshold,
            "total_events_in_window": summary["total_events"],
        },
        "tiers": [
            {
                "name": "tier1",
                "description": "Switch culprit segment to mini model",
                "changes": tier1_changes,
                "projected_savings_usd_per_hr": round(tier1_savings_per_hr, 2),
                "rollback": [
                    f"flagsmith flag delete {c['flag']} --segment {seg_display} --environment {FLAGSMITH_ENV}"
                    for c in tier1_changes
                ],
            },
            {
                "name": "tier2",
                "description": "Switch to mini + reduce steps and chunks",
                "changes": tier2_changes,
                "projected_savings_usd_per_hr": round(tier2_savings_per_hr, 2),
                "rollback": rollback_cmds,
                "assumptions": [
                    f"Tokens scale ~proportionally with steps (ratio={step_ratio:.2f}) and chunks (ratio={chunk_ratio:.2f})",
                ],
            },
        ],
        "assumptions": [
            f"prices.json source: {prices.get('_meta', {}).get('source', 'unknown')} (verified={prices.get('_meta', {}).get('verified', False)})",
            f"Traffic mix of last {window}s: {summary['total_events']} events",
            f"Avg tokens: {int(avg_in)} in, {int(avg_out)} out",
            f"Request rate: {request_rate_per_hr:.0f}/hr (extrapolated)",
        ],
        "rollback": " && ".join(rollback_cmds),
    }

    proposal["hash"] = proposal_hash(proposal)

    path = PROPOSALS_DIR / f"{proposal['id']}.json"
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_created", {
        "proposal_id": proposal["id"],
        "env": FLAGSMITH_ENV,
        "read_source": read_source,
        "cost_per_hr": cost_per_hr,
        "culprit": culprit_segment,
        "tier1_savings": tier1_savings_per_hr,
        "tier2_savings": tier2_savings_per_hr,
    })

    return proposal


def get_latest_proposal() -> dict | None:
    """Get the most recent proposal."""
    proposals = _get_all_proposals()
    if not proposals:
        return None
    return sorted(proposals, key=lambda p: p.get("created_at", ""), reverse=True)[0]


def _get_pending_proposals() -> list[dict]:
    return [p for p in _get_all_proposals() if p.get("status") == "pending"]


def _get_all_proposals() -> list[dict]:
    if not PROPOSALS_DIR.exists():
        return []
    proposals = []
    for f in PROPOSALS_DIR.glob("prop_*.json"):
        try:
            with open(f) as fh:
                proposals.append(json.load(fh))
        except (json.JSONDecodeError, OSError):
            continue
    return proposals


if __name__ == "__main__":
    result = run_agent_cycle()
    if result:
        print(json.dumps(result, indent=2))
    else:
        print("No spike detected or pending proposal already exists.")
