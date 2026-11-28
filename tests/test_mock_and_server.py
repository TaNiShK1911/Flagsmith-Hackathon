"""Tests for mock token scaling, honest source fallback, and process separation."""
from __future__ import annotations

import asyncio
import sys
import types

import app.server as srv
import app.shared as shared


def test_mock_tokens_scale_with_steps_and_chunks():
    low = srv._mock_response("custom-model", "hi", model_tier="frontier", steps=2, chunks=2)
    high = srv._mock_response("custom-model", "hi", model_tier="frontier", steps=8, chunks=6)
    mini = srv._mock_response("custom-model", "hi", model_tier="mini", steps=8, chunks=6)

    assert high["in_tokens"] > low["in_tokens"]
    assert high["out_tokens"] > low["out_tokens"]
    assert high["out_tokens"] > mini["out_tokens"]  # uses model_tier, not substring
    assert low["source"] == "simulated"


def test_call_llm_fallback_sets_simulated_and_reason(monkeypatch):
    monkeypatch.setattr(srv, "MODEL_PROVIDER", "real")

    class BrokenCompletions:
        async def create(self, **kwargs):
            raise RuntimeError("API key invalid")

    class BrokenChat:
        completions = BrokenCompletions()

    class BrokenOpenAI:
        def __init__(self, api_key=None, base_url=None):
            self.chat = BrokenChat()

    fake_openai = types.SimpleNamespace(AsyncOpenAI=BrokenOpenAI)
    monkeypatch.setitem(sys.modules, "openai", fake_openai)

    res = asyncio.run(srv.call_llm("gpt-4o", "hello", model_tier="frontier", steps=4, chunks=3))
    assert res["source"] == "simulated"
    assert "RuntimeError: API key invalid" in res["fallback_reason"]


def test_app_shared_does_not_hold_write_key():
    assert not hasattr(shared, "FLAGSMITH_WRITE_API_KEY")
