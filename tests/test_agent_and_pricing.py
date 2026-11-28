"""Tests for agent flag reading, proposal creation, and hand-computed savings math."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

import agent.core as ag
import app.shared as shared
import app.telemetry as telemetry


FIXED_PRICES = {
    "_meta": {"source": "test-table", "verified": True},
    "models": {
        "gpt-4o": {"tier": "frontier", "input_per_1m": 2.0, "output_per_1m": 10.0},
        "gpt-4o-mini": {"tier": "mini", "input_per_1m": 0.2, "output_per_1m": 1.0},
    },
}


@pytest.fixture
def clean_agent_env(tmp_path, monkeypatch):
    monkeypatch.setattr(shared, "PROPOSALS_DIR", tmp_path)
    monkeypatch.setattr(ag, "PROPOSALS_DIR", tmp_path)
    monkeypatch.setattr(shared, "AUDIT_LOG", tmp_path / "audit_log.jsonl")
    monkeypatch.setattr(telemetry, "TELEMETRY_STORE", tmp_path / "telemetry.jsonl")
    telemetry.clear()
    monkeypatch.setattr(shared, "load_prices", lambda: FIXED_PRICES)
    monkeypatch.setattr(ag, "load_prices", lambda: FIXED_PRICES)
    monkeypatch.setattr(
        ag,
        "load_policy",
        lambda: {
            "thresholds": {"spend_usd_per_hr": 50, "culprit_share": 0.5, "window_seconds": 60},
        },
    )
    monkeypatch.setenv("FRONTIER_MODEL", "gpt-4o")
    monkeypatch.setenv("MINI_MODEL", "gpt-4o-mini")
    monkeypatch.setattr(ag, "FLAGSMITH_SEGMENT_ID", "99")
    monkeypatch.setattr(ag, "FLAGSMITH_ENV", "staging")
    return tmp_path


def _seed_spike_events(count: int = 10):
    now = datetime.now(timezone.utc).isoformat()
    # 1000 in @ $2/1M = $0.002; 500 out @ $10/1M = $0.005 -> $0.007/req
    # 10 reqs in 60s = $0.07 -> $4.20/hr... so use 150 reqs = $1.05 -> $63/hr (> $50/hr)
    for _ in range(count):
        telemetry.record_event({
            "ts": now,
            "identity": "bot-1",
            "segment": "free_tier",
            "endpoint": "/chat",
            "model": "gpt-4o",
            "steps": 6,
            "chunks": 6,
            "in_tokens": 1000,
            "out_tokens": 500,
            "cost_usd": 0.007,
            "source": "simulated",
        })


def test_agent_proposal_uses_real_old_values_and_hand_computed_savings(clean_agent_env, monkeypatch):
    _seed_spike_events(150)

    monkeypatch.setattr(
        ag,
        "read_current_flags",
        lambda segment_id=None, env=None: (
            {"llm_model_tier": "frontier", "max_agent_steps": "12", "rag_context_chunks": "9"},
            "cli",
        ),
    )

    proposal = ag.run_agent_cycle()
    assert proposal is not None
    assert proposal["read_source"] == "cli"
    assert "llm_model_tier" in proposal["rollback"]
    assert "max_agent_steps" in proposal["rollback"]
    assert "rag_context_chunks" in proposal["rollback"]

    t1 = next(t for t in proposal["tiers"] if t["name"] == "tier1")
    t2 = next(t for t in proposal["tiers"] if t["name"] == "tier2")

    assert t2["changes"][0]["old"] == "frontier"
    assert t2["changes"][1]["old"] == "12"
    assert t2["changes"][2]["old"] == "9"

    # Hand computation:
    # 150 reqs in 60s -> rate = 9000 req/hr
    # frontier req = 1000*2e-6 + 500*10e-6 = 0.002 + 0.005 = 0.007
    # mini req = 1000*0.2e-6 + 500*1e-6 = 0.0002 + 0.0005 = 0.0007
    # tier1 savings = (0.007 - 0.0007) * 9000 = 0.0063 * 9000 = 56.70
    assert t1["projected_savings_usd_per_hr"] == pytest.approx(56.70, abs=0.01)

    # tier2: steps=6 -> cap 3 (ratio 0.5), chunks=6 -> cap 3 (ratio 0.5) => combined 0.5
    # tier2 mini req = 0.0007 * 0.5 = 0.00035
    # tier2 savings = (0.007 - 0.00035) * 9000 = 0.00665 * 9000 = 59.85
    assert t2["projected_savings_usd_per_hr"] == pytest.approx(59.85, abs=0.01)


def test_agent_creates_no_proposal_when_flags_unreadable(clean_agent_env, monkeypatch):
    tmp_path = clean_agent_env
    _seed_spike_events(150)

    def fail_read(segment_id=None, env=None):
        raise ag.FlagReadError("CLI missing and no server key")

    monkeypatch.setattr(ag, "read_current_flags", fail_read)

    result = ag.run_agent_cycle()
    assert result == {"error": "CLI missing and no server key"}
    assert list(tmp_path.glob("prop_*.json")) == []
