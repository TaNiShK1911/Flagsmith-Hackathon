"""Telemetry store: append events and query recent spend."""
from __future__ import annotations
import threading
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from app.shared import TELEMETRY_STORE, append_jsonl, read_jsonl


# In-memory buffer for fast queries (also persisted to JSONL)
_lock = threading.Lock()
_events: list[dict] = []


def record_event(event: dict):
    """Record a telemetry event (thread-safe)."""
    if "ts" not in event:
        event["ts"] = datetime.now(timezone.utc).isoformat()
    with _lock:
        _events.append(event)
    append_jsonl(TELEMETRY_STORE, event)


def get_recent_events(window_seconds: float = 60) -> list[dict]:
    """Return events from the last `window_seconds`."""
    cutoff = time.time() - window_seconds
    with _lock:
        result = []
        for e in _events:
            try:
                ts = datetime.fromisoformat(e["ts"]).timestamp()
                if ts >= cutoff:
                    result.append(e)
            except (ValueError, KeyError):
                continue
        return result


def get_spend_summary(window_seconds: float = 60) -> dict:
    """Compute spend aggregates over the recent window."""
    events = get_recent_events(window_seconds)
    if not events:
        return {
            "window_seconds": window_seconds,
            "total_events": 0,
            "total_cost_usd": 0.0,
            "cost_per_hr_usd": 0.0,
            "by_segment": {},
            "by_identity": {},
            "by_model": {},
            "avg_in_tokens": 0,
            "avg_out_tokens": 0,
            "avg_steps": 0,
            "avg_chunks": 0,
            "simulated_count": 0,
            "real_count": 0,
        }

    total_cost = sum(e.get("cost_usd", 0) for e in events)
    # Extrapolate to per-hour
    cost_per_hr = total_cost * (3600 / window_seconds)

    by_segment: dict[str, float] = defaultdict(float)
    by_identity: dict[str, float] = defaultdict(float)
    by_model: dict[str, float] = defaultdict(float)
    simulated = 0
    real = 0
    total_in = 0
    total_out = 0
    total_steps = 0
    total_chunks = 0

    for e in events:
        cost = e.get("cost_usd", 0)
        by_segment[e.get("segment", "unknown")] += cost
        by_identity[e.get("identity", "unknown")] += cost
        by_model[e.get("model", "unknown")] += cost
        total_in += e.get("in_tokens", 0)
        total_out += e.get("out_tokens", 0)
        total_steps += e.get("steps", 0)
        total_chunks += e.get("chunks", 0)
        if e.get("source") == "simulated":
            simulated += 1
        else:
            real += 1

    n = len(events)
    return {
        "window_seconds": window_seconds,
        "total_events": n,
        "total_cost_usd": round(total_cost, 6),
        "cost_per_hr_usd": round(cost_per_hr, 2),
        "by_segment": dict(by_segment),
        "by_identity": dict(by_identity),
        "by_model": dict(by_model),
        "avg_in_tokens": round(total_in / n),
        "avg_out_tokens": round(total_out / n),
        "avg_steps": round(total_steps / n, 1),
        "avg_chunks": round(total_chunks / n, 1),
        "simulated_count": simulated,
        "real_count": real,
    }


def clear():
    """Clear in-memory events (for testing)."""
    with _lock:
        _events.clear()
