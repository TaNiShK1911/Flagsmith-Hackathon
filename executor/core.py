"""
TokenThrottle Executor — applies approved proposals via Flagsmith CLI.

This is the ONLY module with write access to Flagsmith.
Safety: validates proposal hash, checks policy, requires human approval.
"""
from __future__ import annotations

import json
import subprocess
import os
from pathlib import Path

from app.shared import (
    PROPOSALS_DIR,
    FLAGSMITH_SEGMENT_ID,
    FLAGSMITH_ENV,
    load_policy,
    proposal_hash,
    audit,
)


def execute_proposal(proposal_id: str, tier_name: str, confirm_env: str | None = None) -> dict:
    """
    Execute an approved tier of a proposal.
    Validates the hash, checks policy, and runs the CLI commands.
    """
    # 1. Load proposal
    path = PROPOSALS_DIR / f"{proposal_id}.json"
    if not path.exists():
        raise ValueError(f"Proposal {proposal_id} not found")

    with open(path) as f:
        proposal = json.load(f)

    # 2. Validate status
    if proposal.get("status") not in ("pending", "approved"):
        raise ValueError(f"Proposal {proposal_id} has status '{proposal.get('status')}' — cannot execute")

    # 3. Validate hash
    expected_hash = proposal.get("hash")
    computed = proposal_hash(proposal)
    if expected_hash != computed:
        raise ValueError("Proposal hash mismatch — the proposal may have been tampered with")

    # 4. Find the tier
    tier = None
    for t in proposal.get("tiers", []):
        if t.get("name") == tier_name:
            tier = t
            break
    if not tier:
        raise ValueError(f"Tier '{tier_name}' not found in proposal {proposal_id}")

    # 5. Check policy
    policy = load_policy()
    allowed_envs = policy.get("allowed_environments", [])
    allowed_flags = policy.get("allowed_flags", [])
    env = proposal.get("env", FLAGSMITH_ENV)

    if allowed_envs and env not in allowed_envs:
        raise ValueError(f"Environment '{env}' is not allowed by policy")

    if env == "production" and policy.get("production_confirm", True):
        if confirm_env != "production":
            raise ValueError("Production changes require typing 'production' to confirm")

    for change in tier.get("changes", []):
        flag = change.get("flag")
        if allowed_flags and flag not in allowed_flags:
            raise ValueError(f"Flag '{flag}' is not allowed by policy")

    # 6. Apply changes via Flagsmith CLI
    segment_id = FLAGSMITH_SEGMENT_ID
    if not segment_id:
        raise ValueError("FLAGSMITH_FREE_TIER_SEGMENT_ID not set — cannot apply segment override")

    results = []
    for change in tier.get("changes", []):
        flag = change["flag"]
        new_val = change["new"]
        cmd = _build_cli_command("update", flag, new_val, segment_id)
        result = _run_cli(cmd)
        results.append({
            "flag": flag,
            "old": change.get("old"),
            "new": new_val,
            "command": " ".join(cmd),
            "success": result["success"],
            "output": result.get("output", ""),
        })

        audit("flag_updated", {
            "proposal_id": proposal_id,
            "tier": tier_name,
            "flag": flag,
            "old": change.get("old"),
            "new": new_val,
            "success": result["success"],
        })

    # 7. Mark proposal as approved
    proposal["status"] = "approved"
    proposal["approved_tier"] = tier_name
    proposal["approved_at"] = _now_iso()
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_approved", {
        "proposal_id": proposal_id,
        "tier": tier_name,
    })

    return {
        "status": "approved",
        "proposal_id": proposal_id,
        "tier": tier_name,
        "results": results,
    }


def rollback_proposal(proposal_id: str) -> dict:
    """Rollback an approved proposal by removing segment overrides."""
    path = PROPOSALS_DIR / f"{proposal_id}.json"
    if not path.exists():
        raise ValueError(f"Proposal {proposal_id} not found")

    with open(path) as f:
        proposal = json.load(f)

    if proposal.get("status") != "approved":
        raise ValueError(f"Proposal {proposal_id} is not approved — nothing to roll back")

    tier_name = proposal.get("approved_tier", "tier1")
    tier = None
    for t in proposal.get("tiers", []):
        if t.get("name") == tier_name:
            tier = t
            break

    if not tier:
        raise ValueError(f"Approved tier '{tier_name}' not found")

    segment_id = FLAGSMITH_SEGMENT_ID
    if not segment_id:
        raise ValueError("FLAGSMITH_FREE_TIER_SEGMENT_ID not set")

    results = []
    for change in tier.get("changes", []):
        flag = change["flag"]
        old_val = change.get("old", "")
        # Delete the segment override per Flagsmith CLI rollback flow
        cmd = _build_cli_command("delete", flag, old_val, segment_id)
        result = _run_cli(cmd)
        results.append({
            "flag": flag,
            "restored_to": old_val,
            "command": " ".join(cmd),
            "success": result["success"],
        })

        audit("flag_rollback", {
            "proposal_id": proposal_id,
            "flag": flag,
            "restored_to": old_val,
            "success": result["success"],
        })

    proposal["status"] = "rolled_back"
    proposal["rolled_back_at"] = _now_iso()
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_rolled_back", {"proposal_id": proposal_id})

    return {
        "status": "rolled_back",
        "proposal_id": proposal_id,
        "results": results,
    }


def list_proposals() -> list[dict]:
    """List all proposals."""
    if not PROPOSALS_DIR.exists():
        return []
    proposals = []
    for f in PROPOSALS_DIR.glob("prop_*.json"):
        try:
            with open(f) as fh:
                proposals.append(json.load(fh))
        except (json.JSONDecodeError, OSError):
            continue
    return sorted(proposals, key=lambda p: p.get("created_at", ""), reverse=True)


def _build_cli_command(action: str, flag: str, value: str, segment_id: str) -> list[str]:
    """Build a flagsmith CLI command."""
    if action == "update":
        return ["flagsmith", "flag", "update", flag, "--value", value, "--segment", segment_id]
    elif action == "delete":
        return ["flagsmith", "flag", "delete", flag, "--segment", segment_id]
    return []


def _run_cli(cmd: list[str]) -> dict:
    """Run a CLI command and return the result."""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return {
            "success": result.returncode == 0,
            "output": result.stdout.strip(),
            "error": result.stderr.strip() if result.returncode != 0 else "",
            "command": " ".join(cmd),
        }
    except FileNotFoundError:
        return {
            "success": False,
            "output": "",
            "error": "flagsmith CLI not found. Install with: pip install flagsmith-cli",
            "command": " ".join(cmd),
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "output": "",
            "error": "Command timed out after 30s",
            "command": " ".join(cmd),
        }


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
