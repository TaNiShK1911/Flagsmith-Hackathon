"""Tests for executor safety, CLI env/args, failure handling, and rollback."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

import app.shared as shared
import executor.core as ex


def _make_proposal(tmp_path: Path, env: str = "staging", tier2_flags: bool = True) -> dict:
    changes_t1 = [{"flag": "llm_model_tier", "old": "frontier", "new": "mini"}]
    changes_t2 = [
        {"flag": "llm_model_tier", "old": "frontier", "new": "mini"},
        {"flag": "max_agent_steps", "old": "10", "new": "3"},
        {"flag": "rag_context_chunks", "old": "8", "new": "3"},
    ]
    prop = {
        "id": "prop_test123",
        "status": "pending",
        "created_at": "2026-11-28T00:00:00Z",
        "env": env,
        "read_source": "cli",
        "target_segment": "free_tier",
        "tiers": [
            {"name": "tier1", "changes": changes_t1, "projected_savings_usd_per_hr": 10.0},
            {"name": "tier2", "changes": changes_t2 if tier2_flags else changes_t1, "projected_savings_usd_per_hr": 20.0},
        ],
    }
    prop["hash"] = shared.proposal_hash(prop)
    (tmp_path / f"{prop['id']}.json").write_text(json.dumps(prop, indent=2))
    return prop


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(shared, "PROPOSALS_DIR", tmp_path)
    monkeypatch.setattr(ex, "PROPOSALS_DIR", tmp_path)
    audit_file = tmp_path / "audit_log.jsonl"
    monkeypatch.setattr(shared, "AUDIT_LOG", audit_file)
    monkeypatch.setattr(ex, "FLAGSMITH_SEGMENT_ID", "42")
    monkeypatch.setenv("FLAGSMITH_WRITE_API_KEY", "write_secret_key")
    monkeypatch.setenv("FLAGSMITH_API_URL", "https://edge.api.flagsmith.com/api/v1/")
    monkeypatch.delenv("FLAGSMITH_CLI_API_URL", raising=False)
    return tmp_path, audit_file


def test_cli_failure_keeps_status_not_approved_and_audits(isolated_env, monkeypatch):
    tmp_path, audit_file = isolated_env
    _make_proposal(tmp_path, env="staging")
    calls = []

    def fake_run(cmd, capture_output=True, text=True, timeout=30, env=None):
        calls.append((cmd, env))
        if cmd[1:3] == ["flag", "list"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        # First update succeeds, second fails
        if "llm_model_tier" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ex.ExecutorError) as exc:
        ex.execute_proposal("prop_test123", "tier2")

    assert exc.value.status_code == 502
    assert len(exc.value.results) == 2  # stopped at first failure
    assert exc.value.results[0]["success"] is True
    assert exc.value.results[1]["success"] is False

    saved = json.loads((tmp_path / "prop_test123.json").read_text())
    assert saved["status"] == "failed"  # not approved, rollback still available

    audit_entries = [json.loads(line) for line in audit_file.read_text().splitlines()]
    assert any(e["action"] == "flag_update_failed" and "boom" in e["error"] for e in audit_entries)


def test_first_cli_failure_keeps_pending(isolated_env, monkeypatch):
    tmp_path, _ = isolated_env
    _make_proposal(tmp_path, env="staging")

    def fake_run(cmd, capture_output=True, text=True, timeout=30, env=None):
        if cmd[1:3] == ["flag", "list"]:
            return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")
        return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="denied")

    monkeypatch.setattr(subprocess, "run", fake_run)

    with pytest.raises(ex.ExecutorError):
        ex.execute_proposal("prop_test123", "tier1")

    saved = json.loads((tmp_path / "prop_test123.json").read_text())
    assert saved["status"] == "pending"


def test_every_command_includes_env_and_clean_subprocess_env(isolated_env, monkeypatch):
    tmp_path, _ = isolated_env
    _make_proposal(tmp_path, env="staging")
    seen_cmds = []
    seen_envs = []

    def fake_run(cmd, capture_output=True, text=True, timeout=30, env=None):
        seen_cmds.append(cmd)
        seen_envs.append(env)
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = ex.execute_proposal("prop_test123", "tier2")
    assert res["status"] == "approved"

    assert len(seen_cmds) == 4  # 1 list + 3 updates
    for cmd, sub_env in zip(seen_cmds, seen_envs):
        assert "--environment" in cmd
        assert cmd[cmd.index("--environment") + 1] == "staging"
        assert sub_env["FLAGSMITH_API_KEY"] == "write_secret_key"
        assert "FLAGSMITH_API_URL" not in sub_env  # Edge API URL stripped


def test_policy_blocks_disallowed_env_and_flag(isolated_env, monkeypatch):
    tmp_path, _ = isolated_env
    _make_proposal(tmp_path, env="qa")
    with pytest.raises(ex.ExecutorError) as exc:
        ex.execute_proposal("prop_test123", "tier1")
    assert exc.value.status_code == 403

    # Disallowed flag
    prop = {
        "id": "prop_badflag",
        "status": "pending",
        "env": "staging",
        "tiers": [{"name": "tier1", "changes": [{"flag": "secret_flag", "old": "a", "new": "b"}]}],
    }
    prop["hash"] = shared.proposal_hash(prop)
    (tmp_path / "prop_badflag.json").write_text(json.dumps(prop))
    with pytest.raises(ex.ExecutorError) as exc2:
        ex.execute_proposal("prop_badflag", "tier1")
    assert exc2.value.status_code == 403


def test_tampered_proposal_rejected(isolated_env):
    tmp_path, _ = isolated_env
    prop = _make_proposal(tmp_path, env="staging")
    prop["tiers"][0]["changes"][0]["new"] = "tampered"
    (tmp_path / f"{prop['id']}.json").write_text(json.dumps(prop))

    with pytest.raises(ex.ExecutorError, match="hash mismatch"):
        ex.execute_proposal("prop_test123", "tier1")


def test_production_requires_typed_confirmation(isolated_env, monkeypatch):
    tmp_path, _ = isolated_env
    _make_proposal(tmp_path, env="production")
    monkeypatch.setattr(
        ex,
        "load_policy",
        lambda: {
            "allowed_environments": ["staging", "production"],
            "allowed_flags": ["llm_model_tier"],
            "production_confirm": True,
        },
    )
    with pytest.raises(ex.ExecutorError, match="production"):
        ex.execute_proposal("prop_test123", "tier1", confirm_env=None)

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr=""),
    )
    res = ex.execute_proposal("prop_test123", "tier1", confirm_env="production")
    assert res["status"] == "approved"


def test_rollback_deletes_all_flags_in_tier(isolated_env, monkeypatch):
    tmp_path, _ = isolated_env
    prop = _make_proposal(tmp_path, env="staging")
    prop["status"] = "approved"
    prop["approved_tier"] = "tier2"
    (tmp_path / f"{prop['id']}.json").write_text(json.dumps(prop))

    seen_cmds = []

    def fake_run(cmd, **kw):
        seen_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="[]", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = ex.rollback_proposal("prop_test123")
    assert res["status"] == "rolled_back"
    deleted_flags = [c[3] for c in seen_cmds if c[1:3] == ["flag", "delete"]]
    assert deleted_flags == ["llm_model_tier", "max_agent_steps", "rag_context_chunks"]
