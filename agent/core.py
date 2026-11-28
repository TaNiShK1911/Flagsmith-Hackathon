"""
TokenThrottle Agent — detect, diagnose, propose.

This module has NO write access to Flagsmith. It only reads flags,
analyzes telemetry, and writes proposal files.
"""
from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from app.shared import (
    PROPOSALS_DIR,
    compute_cost,
    get_model_for_tier,
    get_price,
    load_policy,
    load_prices,
    new_proposal_id,
    proposal_hash,
    audit,
    FLAGSMITH_SEGMENT_ID,
    FLAGSMITH_ENV,
)
from app.telemetry import get_spend_summary, get_recent_events


def run_agent_cycle() -> dict | None:
    """
    One cycle: detect spike → diagnose culprit → propose changes.
    Returns the proposal dict if one was created, else None.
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
        return None  # No spike

    print(f"[agent] 🚨 Spike detected: ${cost_per_hr:.2f}/hr (threshold: ${threshold}/hr)")

    # --- DIAGNOSE ---
    by_segment = summary.get("by_segment", {})
    total_cost = summary.get("total_cost_usd", 0)
    if total_cost == 0:
        return None

    # Find the culprit segment
    culprit_segment = None
    culprit_share = 0.0
    for seg, cost in by_segment.items():
        share = cost / total_cost
        if share >= culprit_share_min:
            culprit_segment = seg
            culprit_share = share
            break

    if not culprit_segment:
        # No single segment dominates — take the largest
        if by_segment:
            culprit_segment = max(by_segment, key=by_segment.get)
            culprit_share = by_segment[culprit_segment] / total_cost
        else:
            return None

    # Find top identity
    by_identity = summary.get("by_identity", {})
    top_identity = max(by_identity, key=by_identity.get) if by_identity else "unknown"
    top_identity_share = (
        by_identity.get(top_identity, 0) / total_cost if total_cost > 0 else 0
    )

    print(f"[agent] Culprit: {culprit_segment} ({culprit_share:.0%} of spend)")
    print(f"[agent] Top identity: {top_identity} ({top_identity_share:.0%})")

    # --- Check for existing pending proposal ---
    existing = _get_pending_proposals()
    if existing:
        print(f"[agent] Pending proposal already exists: {existing[0].get('id')}")
        return None

    # --- PROPOSE ---
    prices = load_prices()
    frontier_model = get_model_for_tier("frontier")
    mini_model = get_model_for_tier("mini")

    # Current averages from the culprit segment's events
    events = get_recent_events(window)
    segment_events = [e for e in events if e.get("segment") == culprit_segment]
    if not segment_events:
        segment_events = events  # Fallback to all events

    avg_in = sum(e.get("in_tokens", 0) for e in segment_events) / len(segment_events)
    avg_out = sum(e.get("out_tokens", 0) for e in segment_events) / len(segment_events)
    avg_steps = sum(e.get("steps", 0) for e in segment_events) / len(segment_events)
    avg_chunks = sum(e.get("chunks", 0) for e in segment_events) / len(segment_events)
    request_rate_per_hr = len(segment_events) * (3600 / window)

    # Tier 1: Switch model frontier → mini
    frontier_cost_per_req = compute_cost(frontier_model, int(avg_in), int(avg_out))
    mini_cost_per_req = compute_cost(mini_model, int(avg_in), int(avg_out))
    tier1_savings_per_hr = (frontier_cost_per_req - mini_cost_per_req) * request_rate_per_hr

    # Tier 2: Tier 1 + reduce steps and chunks
    # Assumption: tokens scale roughly proportionally with steps and chunks
    tier2_step_cap = 3
    tier2_chunk_cap = 3
    step_ratio = min(tier2_step_cap, avg_steps) / max(avg_steps, 1)
    chunk_ratio = min(tier2_chunk_cap, avg_chunks) / max(avg_chunks, 1)
    # Combined scaling factor (average of step and chunk reduction)
    combined_ratio = (step_ratio + chunk_ratio) / 2
    tier2_mini_cost_per_req = mini_cost_per_req * combined_ratio
    tier2_savings_per_hr = (frontier_cost_per_req - tier2_mini_cost_per_req) * request_rate_per_hr

    segment_id = FLAGSMITH_SEGMENT_ID or "<segment_id>"

    proposal = {
        "id": new_proposal_id(),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "env": FLAGSMITH_ENV,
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
                "changes": [
                    {
                        "flag": "llm_model_tier",
                        "old": "frontier",
                        "new": "mini",
                    }
                ],
                "projected_savings_usd_per_hr": round(tier1_savings_per_hr, 2),
            },
            {
                "name": "tier2",
                "description": "Switch to mini + reduce steps and chunks",
                "changes": [
                    {"flag": "llm_model_tier", "old": "frontier", "new": "mini"},
                    {"flag": "max_agent_steps", "old": str(int(avg_steps)), "new": str(tier2_step_cap)},
                    {"flag": "rag_context_chunks", "old": str(int(avg_chunks)), "new": str(tier2_chunk_cap)},
                ],
                "projected_savings_usd_per_hr": round(tier2_savings_per_hr, 2),
                "assumptions": [
                    f"Tokens scale ~proportionally with steps (ratio={step_ratio:.2f}) and chunks (ratio={chunk_ratio:.2f})",
                ],
            },
        ],
        "assumptions": [
            f"prices.json dated {prices.get('_meta', {}).get('source', 'unknown')}",
            f"Traffic mix of last {window}s: {summary['total_events']} events",
            f"Avg tokens: {int(avg_in)} in, {int(avg_out)} out",
            f"Request rate: {request_rate_per_hr:.0f}/hr (extrapolated)",
        ],
        "rollback": f"flagsmith flag delete llm_model_tier --segment {segment_id}",
    }

    # Compute hash
    proposal["hash"] = proposal_hash(proposal)

    # Save proposal
    path = PROPOSALS_DIR / f"{proposal['id']}.json"
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_created", {
        "proposal_id": proposal["id"],
        "cost_per_hr": cost_per_hr,
        "culprit": culprit_segment,
        "tier1_savings": tier1_savings_per_hr,
        "tier2_savings": tier2_savings_per_hr,
    })

    print(f"[agent] ✅ Proposal created: {proposal['id']}")
    print(f"[agent]   Tier 1 savings: ${tier1_savings_per_hr:.2f}/hr")
    print(f"[agent]   Tier 2 savings: ${tier2_savings_per_hr:.2f}/hr")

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


def read_flag_via_cli(flag_name: str, default: str = "") -> str:
    """Read current flag state via `flagsmith flag get <flag> --json` (read-only)."""
    import subprocess
    try:
        res = subprocess.run(
            ["flagsmith", "flag", "get", flag_name, "--json"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            if isinstance(data, dict):
                return str(data.get("feature_state_value", default))
    except (FileNotFoundError, subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        pass
    return default


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="TokenThrottle Agent")
    parser.add_argument(
        "--scripted",
        action="store_true",
        help="Run deterministic detection and proposal generation without any LLM",
    )
    args = parser.parse_args()
    proposal = run_agent_cycle()
    if proposal:
        print(json.dumps(proposal, indent=2))
    else:
        print("No spike detected or pending proposal already exists.")
