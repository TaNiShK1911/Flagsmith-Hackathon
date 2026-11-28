"""Shared configuration and utilities for TokenThrottle."""
import json
import os
import hashlib
import time
import uuid
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
PROPOSALS_DIR = ROOT / "proposals"
PROPOSALS_DIR.mkdir(exist_ok=True)

AUDIT_LOG = ROOT / "audit_log.jsonl"
TELEMETRY_STORE = ROOT / "telemetry_store.jsonl"


def load_prices() -> dict:
    with open(CONFIG_DIR / "prices.json") as f:
        return json.load(f)


def load_policy() -> dict:
    with open(CONFIG_DIR / "policy.yml") as f:
        return yaml.safe_load(f)


def get_price(model_name: str, direction: str = "input") -> float:
    """Get price per token for a model. direction is 'input' or 'output'."""
    prices = load_prices()
    model = prices["models"].get(model_name)
    if not model:
        # Fallback: try to match by tier
        return 0.0
    key = f"{direction}_per_1m"
    return model.get(key, 0.0) / 1_000_000


def get_model_for_tier(tier: str) -> str:
    """Return the configured model name for a tier (frontier/mini)."""
    if tier == "frontier":
        return os.getenv("FRONTIER_MODEL", "gpt-4o")
    return os.getenv("MINI_MODEL", "gpt-4o-mini")


def compute_cost(model_name: str, in_tokens: int, out_tokens: int) -> float:
    """Compute USD cost from token counts."""
    return (
        in_tokens * get_price(model_name, "input")
        + out_tokens * get_price(model_name, "output")
    )


def proposal_hash(proposal: dict) -> str:
    """SHA-256 of the proposal fields that must not change after approval."""
    canonical = json.dumps(
        {k: v for k, v in proposal.items() if k not in ("id", "hash", "status")},
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def new_proposal_id() -> str:
    return f"prop_{uuid.uuid4().hex[:12]}"


def append_jsonl(path: Path, record: dict):
    with open(path, "a") as f:
        f.write(json.dumps(record) + "\n")


def read_jsonl(path: Path, max_age_seconds: float | None = None) -> list[dict]:
    """Read JSONL, optionally filtering to recent records."""
    if not path.exists():
        return []
    records = []
    cutoff = time.time() - max_age_seconds if max_age_seconds else None
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if cutoff and rec.get("ts"):
                    from datetime import datetime, timezone
                    ts = datetime.fromisoformat(rec["ts"]).timestamp()
                    if ts < cutoff:
                        continue
                records.append(rec)
            except (json.JSONDecodeError, ValueError):
                continue
    return records


def audit(action: str, details: dict):
    """Append to the audit log."""
    from datetime import datetime, timezone
    append_jsonl(AUDIT_LOG, {
        "ts": datetime.now(timezone.utc).isoformat(),
        "action": action,
        **details,
    })


# Flagsmith settings (read-only for app + agent; write key is only in .env.executor)
FLAGSMITH_SERVER_KEY = os.getenv("FLAGSMITH_SERVER_KEY", "")
FLAGSMITH_API_URL = os.getenv("FLAGSMITH_API_URL", "https://edge.api.flagsmith.com/api/v1/")
FLAGSMITH_ENV = os.getenv("FLAGSMITH_ENVIRONMENT", "staging")
FLAGSMITH_SEGMENT_ID = os.getenv("FLAGSMITH_FREE_TIER_SEGMENT_ID", "")
EXECUTOR_URL = os.getenv("EXECUTOR_URL", "http://127.0.0.1:8001")
MODEL_PROVIDER = os.getenv("MODEL_PROVIDER", "mock")
PORT = int(os.getenv("PORT", "8000"))
DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "3000"))
