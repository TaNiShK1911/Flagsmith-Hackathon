"""
TokenThrottle Executor — applies approved proposals via Flagsmith CLI.

This is the ONLY module with write access to Flagsmith.
Safety: validates proposal hash, checks policy, requires human approval.
"""
from __future__ import annotations

import json
import os
import subprocess

from app.shared import (
    FLAGSMITH_ENV,
    FLAGSMITH_SEGMENT_ID,
    PROPOSALS_DIR,
    audit,
    load_policy,
    proposal_hash,
)

CLI_INSTALL_HELP = (
    "flagsmith CLI not found. Install with: "
    "curl -fsSL https://get.flagsmith.com | sh "
    "(or brew install Flagsmith/tap/flagsmith)"
)


class ExecutorError(Exception):
    """Raised when execution or rollback fails, carrying per-flag results."""

    def __init__(self, message: str, results: list[dict] | None = None, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.results = results or []
        self.status_code = status_code


def _build_cli_env() -> dict[str, str]:
    """Build subprocess env for the Flagsmith CLI.

    Sets FLAGSMITH_API_KEY from FLAGSMITH_WRITE_API_KEY, strips any Edge API URL
    used by the app, and only sets FLAGSMITH_API_URL if FLAGSMITH_CLI_API_URL is set.
    """
    sub_env = os.environ.copy()
    write_key = os.getenv("FLAGSMITH_WRITE_API_KEY", "")
    if write_key:
        sub_env["FLAGSMITH_API_KEY"] = write_key
    sub_env.pop("FLAGSMITH_API_URL", None)
    cli_api_url = os.getenv("FLAGSMITH_CLI_API_URL", "").strip()
    if cli_api_url:
        sub_env["FLAGSMITH_API_URL"] = cli_api_url
    return sub_env


def _build_cli_command(
    action: str,
    flag: str | None = None,
    value: str | None = None,
    segment_id: str | None = None,
    env: str = "",
    value_type: str | None = None,
) -> list[str]:
    """Build a flagsmith CLI command with explicit environment and --no-input."""
    if action == "list":
        cmd = ["flagsmith", "flag", "list", "--json", "--no-input", "--environment", env]
    elif action == "update" and flag is not None and value is not None and segment_id:
        cmd = [
            "flagsmith",
            "flag",
            "update",
            flag,
            "--value",
            str(value),
            "--segment",
            str(segment_id),
            "--environment",
            env,
            "--no-input",
            "--yes",
        ]
        if value_type:
            cmd.extend(["--type", value_type])
    elif action == "delete" and flag is not None and segment_id:
        cmd = [
            "flagsmith",
            "flag",
            "delete",
            flag,
            "--segment",
            str(segment_id),
            "--environment",
            env,
            "--no-input",
            "--yes",
        ]
    else:
        return []

    project = os.getenv("FLAGSMITH_PROJECT", "").strip()
    if project:
        cmd.extend(["--project", project])
    return cmd


def _run_cli(cmd: list[str]) -> dict:
    """Run a CLI command with explicit credentials and return the result."""
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            env=_build_cli_env(),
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
            "error": CLI_INSTALL_HELP,
            "command": " ".join(cmd),
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "output": "",
            "error": "Command timed out after 30s",
            "command": " ".join(cmd),
        }


def _verify_cli_read(env: str) -> None:
    """Run a read (`flagsmith flag list --json`) before any write and abort if it fails."""
    cmd = _build_cli_command("list", env=env)
    res = _run_cli(cmd)
    if not res["success"]:
        err = res.get("error") or res.get("output") or "Unknown CLI error"
        raise ExecutorError(
            f"Pre-write Flagsmith CLI read failed for environment '{env}': {err}",
            results=[{"action": "pre_write_read", "command": res["command"], "success": False, "error": err}],
            status_code=502,
        )


def _infer_value_type(value: str) -> str | None:
    """Return 'integer' if value looks like an integer, else None."""
    try:
        int(str(value))
        return "integer"
    except (ValueError, TypeError):
        return None


def execute_proposal(proposal_id: str, tier_name: str, confirm_env: str | None = None) -> dict:
    """
    Execute an approved tier of a proposal.
    Validates the hash, checks policy, runs pre-write read, and runs CLI commands.
    Stops at the first failure and only marks `approved` if every command succeeds.
    """
    path = PROPOSALS_DIR / f"{proposal_id}.json"
    if not path.exists():
        raise ExecutorError(f"Proposal {proposal_id} not found", status_code=404)

    with open(path) as f:
        proposal = json.load(f)

    if proposal.get("status") not in ("pending", "failed"):
        raise ExecutorError(
            f"Proposal {proposal_id} has status '{proposal.get('status')}' — cannot execute",
            status_code=400,
        )

    expected_hash = proposal.get("hash")
    computed = proposal_hash(proposal)
    if expected_hash != computed:
        raise ExecutorError(
            "Proposal hash mismatch — the proposal may have been tampered with",
            status_code=400,
        )

    tier = next((t for t in proposal.get("tiers", []) if t.get("name") == tier_name), None)
    if not tier:
        raise ExecutorError(f"Tier '{tier_name}' not found in proposal {proposal_id}", status_code=404)

    policy = load_policy()
    allowed_envs = policy.get("allowed_environments", [])
    allowed_flags = policy.get("allowed_flags", [])
    env = proposal.get("env") or FLAGSMITH_ENV

    if allowed_envs and env not in allowed_envs:
        raise ExecutorError(f"Environment '{env}' is not allowed by policy", status_code=403)

    if env == "production" and policy.get("production_confirm", True):
        if confirm_env != "production":
            raise ExecutorError("Production changes require typing 'production' to confirm", status_code=400)

    for change in tier.get("changes", []):
        flag = change.get("flag")
        if allowed_flags and flag not in allowed_flags:
            raise ExecutorError(f"Flag '{flag}' is not allowed by policy", status_code=403)

    segment_id = FLAGSMITH_SEGMENT_ID
    if not segment_id:
        raise ExecutorError("FLAGSMITH_FREE_TIER_SEGMENT_ID not set — cannot apply segment override", status_code=400)

    # Pre-write read verification in target environment
    _verify_cli_read(env)

    results = []
    any_succeeded = False
    for change in tier.get("changes", []):
        flag = change["flag"]
        new_val = str(change["new"])
        val_type = _infer_value_type(new_val)
        cmd = _build_cli_command("update", flag=flag, value=new_val, segment_id=segment_id, env=env, value_type=val_type)
        result = _run_cli(cmd)
        entry = {
            "flag": flag,
            "old": change.get("old"),
            "new": new_val,
            "command": result["command"],
            "success": result["success"],
            "output": result.get("output", ""),
            "error": result.get("error", ""),
        }
        results.append(entry)

        if result["success"]:
            any_succeeded = True
            audit("flag_updated", {
                "proposal_id": proposal_id,
                "tier": tier_name,
                "env": env,
                "flag": flag,
                "old": change.get("old"),
                "new": new_val,
                "success": True,
            })
        else:
            audit("flag_update_failed", {
                "proposal_id": proposal_id,
                "tier": tier_name,
                "env": env,
                "flag": flag,
                "old": change.get("old"),
                "new": new_val,
                "error": result.get("error", "Unknown CLI error"),
            })
            if any_succeeded:
                proposal["status"] = "failed"
                proposal["approved_tier"] = tier_name
                with open(path, "w") as f:
                    json.dump(proposal, f, indent=2)
            raise ExecutorError(
                f"Flag update failed for '{flag}': {result.get('error', 'Unknown CLI error')}",
                results=results,
                status_code=502,
            )

    proposal["status"] = "approved"
    proposal["approved_tier"] = tier_name
    proposal["approved_at"] = _now_iso()
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_approved", {
        "proposal_id": proposal_id,
        "tier": tier_name,
        "env": env,
    })

    return {
        "status": "approved",
        "proposal_id": proposal_id,
        "tier": tier_name,
        "env": env,
        "results": results,
    }


def rollback_proposal(proposal_id: str) -> dict:
    """Rollback an approved or partially-failed proposal by removing segment overrides."""
    path = PROPOSALS_DIR / f"{proposal_id}.json"
    if not path.exists():
        raise ExecutorError(f"Proposal {proposal_id} not found", status_code=404)

    with open(path) as f:
        proposal = json.load(f)

    if proposal.get("status") not in ("approved", "failed"):
        raise ExecutorError(
            f"Proposal {proposal_id} has status '{proposal.get('status')}' — nothing to roll back",
            status_code=400,
        )

    tier_name = proposal.get("approved_tier", "tier1")
    tier = next((t for t in proposal.get("tiers", []) if t.get("name") == tier_name), None)
    if not tier:
        raise ExecutorError(f"Approved tier '{tier_name}' not found", status_code=404)

    policy = load_policy()
    allowed_envs = policy.get("allowed_environments", [])
    env = proposal.get("env") or FLAGSMITH_ENV
    if allowed_envs and env not in allowed_envs:
        raise ExecutorError(f"Environment '{env}' is not allowed by policy", status_code=403)

    segment_id = FLAGSMITH_SEGMENT_ID
    if not segment_id:
        raise ExecutorError("FLAGSMITH_FREE_TIER_SEGMENT_ID not set", status_code=400)

    _verify_cli_read(env)

    results = []
    for change in tier.get("changes", []):
        flag = change["flag"]
        old_val = change.get("old", "")
        cmd = _build_cli_command("delete", flag=flag, segment_id=segment_id, env=env)
        result = _run_cli(cmd)
        results.append({
            "flag": flag,
            "restored_to": old_val,
            "command": result["command"],
            "success": result["success"],
            "output": result.get("output", ""),
            "error": result.get("error", ""),
        })

        if result["success"]:
            audit("flag_rollback", {
                "proposal_id": proposal_id,
                "env": env,
                "flag": flag,
                "restored_to": old_val,
                "success": True,
            })
        else:
            audit("flag_rollback_failed", {
                "proposal_id": proposal_id,
                "env": env,
                "flag": flag,
                "error": result.get("error", "Unknown CLI error"),
            })
            raise ExecutorError(
                f"Rollback failed for '{flag}': {result.get('error', 'Unknown CLI error')}",
                results=results,
                status_code=502,
            )

    proposal["status"] = "rolled_back"
    proposal["rolled_back_at"] = _now_iso()
    with open(path, "w") as f:
        json.dump(proposal, f, indent=2)

    audit("proposal_rolled_back", {"proposal_id": proposal_id, "env": env})

    return {
        "status": "rolled_back",
        "proposal_id": proposal_id,
        "env": env,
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


def _now_iso() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat()
