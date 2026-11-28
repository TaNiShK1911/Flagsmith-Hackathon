"""
TokenThrottle Demo App — /chat endpoint + simulator + API for the dashboard.

Reads Flagsmith flags per identity, calls the LLM (or mock), logs telemetry.
"""
from __future__ import annotations

import asyncio
import os
import random
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
import httpx
from pydantic import BaseModel

from app.shared import (
    EXECUTOR_URL,
    MODEL_PROVIDER,
    PROPOSALS_DIR,
    FLAGSMITH_SERVER_KEY,
    compute_cost,
    get_model_for_tier,
    load_prices,
    load_policy,
    PORT,
)
from app.telemetry import record_event, get_spend_summary, get_recent_events, clear as clear_telemetry
from app.flagsmith_client import get_flags_for_identity
from agent.core import run_agent_cycle, get_latest_proposal
from executor.core import list_proposals

# ---------------------------------------------------------------------------
# Mock token scaling constants (linear model in steps & chunks)
# ---------------------------------------------------------------------------
MOCK_BASE_IN_TOKENS = 200
MOCK_TOKENS_PER_STEP = 120
MOCK_TOKENS_PER_CHUNK = 150
MOCK_BASE_OUT_TOKENS = 80
MOCK_OUT_TOKENS_PER_STEP = 45
MOCK_FRONTIER_OUT_MULTIPLIER = 1.2

# ---------------------------------------------------------------------------
# LLM call (real or mock)
# ---------------------------------------------------------------------------

async def call_llm(
    model: str,
    prompt: str,
    model_tier: str = "frontier",
    steps: int = 1,
    chunks: int = 1,
) -> dict:
    """Call the LLM or return a mock response with honest source labeling."""
    if MODEL_PROVIDER == "real":
        try:
            from openai import AsyncOpenAI
            api_key = os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY")
            base_url = os.getenv("OPENAI_BASE_URL") or None
            client = AsyncOpenAI(api_key=api_key, base_url=base_url)
            resp = await client.chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=256,
            )
            usage = resp.usage
            return {
                "text": resp.choices[0].message.content,
                "model": model,
                "in_tokens": usage.prompt_tokens,
                "out_tokens": usage.completion_tokens,
                "source": "real",
                "fallback_reason": None,
            }
        except Exception as e:
            # Honest fallback to mock: label as simulated with fallback_reason
            return _mock_response(
                model,
                prompt,
                model_tier=model_tier,
                steps=steps,
                chunks=chunks,
                fallback_reason=f"{type(e).__name__}: {e}",
            )
    return _mock_response(model, prompt, model_tier=model_tier, steps=steps, chunks=chunks)


def _mock_response(
    model: str,
    prompt: str,
    model_tier: str = "frontier",
    steps: int = 1,
    chunks: int = 1,
    fallback_reason: str | None = None,
) -> dict:
    """Generate a deterministic-linear mock response scaled by steps and chunks."""
    is_frontier = model_tier == "frontier"
    in_tokens = (
        MOCK_BASE_IN_TOKENS
        + steps * MOCK_TOKENS_PER_STEP
        + chunks * MOCK_TOKENS_PER_CHUNK
    )
    out_base = MOCK_BASE_OUT_TOKENS + steps * MOCK_OUT_TOKENS_PER_STEP
    out_tokens = int(out_base * MOCK_FRONTIER_OUT_MULTIPLIER) if is_frontier else out_base
    text = (
        f"[Mock {model} ({model_tier})] Response for '{prompt[:50]}...' "
        f"(steps={steps}, chunks={chunks})"
    )
    return {
        "text": text,
        "model": model,
        "in_tokens": in_tokens,
        "out_tokens": out_tokens,
        "source": "simulated",
        "fallback_reason": fallback_reason,
    }

# ---------------------------------------------------------------------------
# App lifecycle — start background agent
# ---------------------------------------------------------------------------

_agent_task: asyncio.Task | None = None

async def _agent_loop():
    """Background loop that runs the agent detection cycle."""
    interval = int(os.getenv("AGENT_INTERVAL_SECONDS", "10"))
    while True:
        try:
            await asyncio.to_thread(run_agent_cycle)
        except Exception as e:
            print(f"[agent] error: {e}")
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _agent_task
    _agent_task = asyncio.create_task(_agent_loop())
    print(f"[tokenthrottle] Agent loop started (interval={os.getenv('AGENT_INTERVAL_SECONDS', '10')}s)")
    yield
    if _agent_task:
        _agent_task.cancel()

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="TokenThrottle", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

# ---------------------------------------------------------------------------
# Request/Response models
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str
    identity: str = "user-123"
    plan: str = "free"  # "free" or "pro" — determines segment

class ChatResponse(BaseModel):
    reply: str
    model_used: str
    model_tier: str
    in_tokens: int
    out_tokens: int
    cost_usd: float
    max_steps: int
    rag_chunks: int
    source: str
    fallback_reason: str | None = None

class SimulateRequest(BaseModel):
    requests_count: int = 50
    identity: str = "runaway-bot-99"
    plan: str = "free"
    delay_ms: int = 100

# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------

@app.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """Main chat endpoint. Reads flags, calls LLM, logs telemetry."""
    # 1. Get flags from Flagsmith for this identity
    if FLAGSMITH_SERVER_KEY and FLAGSMITH_SERVER_KEY != "ser.xxxxxxxxxxxxxxxxxxxxxxxxxxxxx":
        try:
            flags = await get_flags_for_identity(req.identity, {"plan": req.plan})
        except Exception:
            # Fallback defaults if Flagsmith is unreachable
            flags = {
                "llm_model_tier": "frontier",
                "max_agent_steps": 10,
                "rag_context_chunks": 8,
            }
    else:
        # No Flagsmith key configured — use defaults
        flags = {
            "llm_model_tier": "frontier",
            "max_agent_steps": 10,
            "rag_context_chunks": 8,
        }

    model_tier = str(flags.get("llm_model_tier", "frontier"))
    max_steps = int(flags.get("max_agent_steps", 10))
    rag_chunks = int(flags.get("rag_context_chunks", 8))

    # 2. Determine which model to call
    model = get_model_for_tier(model_tier)

    # 3. Build the prompt (simulate step/chunk usage)
    steps_used = min(random.randint(3, 10), max_steps)
    chunks_used = min(random.randint(2, 10), rag_chunks)
    full_prompt = f"[Steps: {steps_used}/{max_steps}, Chunks: {chunks_used}/{rag_chunks}] {req.message}"

    # 4. Call LLM
    result = await call_llm(
        model,
        full_prompt,
        model_tier=model_tier,
        steps=steps_used,
        chunks=chunks_used,
    )

    # 5. Compute cost
    cost = compute_cost(model, result["in_tokens"], result["out_tokens"])

    # 6. Determine segment
    segment = "free_tier" if req.plan == "free" else "pro_tier"

    # 7. Log telemetry
    event = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "identity": req.identity,
        "segment": segment,
        "endpoint": "/chat",
        "model": model,
        "steps": steps_used,
        "chunks": chunks_used,
        "in_tokens": result["in_tokens"],
        "out_tokens": result["out_tokens"],
        "cost_usd": round(cost, 6),
        "source": result["source"],
    }
    if result.get("fallback_reason"):
        event["fallback_reason"] = result["fallback_reason"]
    record_event(event)

    return ChatResponse(
        reply=result["text"],
        model_used=model,
        model_tier=model_tier,
        in_tokens=result["in_tokens"],
        out_tokens=result["out_tokens"],
        cost_usd=round(cost, 6),
        max_steps=max_steps,
        rag_chunks=rag_chunks,
        source=result["source"],
        fallback_reason=result.get("fallback_reason"),
    )


@app.post("/simulate")
async def simulate(req: SimulateRequest):
    """Fire simulated traffic through the /chat endpoint."""
    results = []
    for i in range(req.requests_count):
        chat_req = ChatRequest(
            message=f"Automated request #{i+1}: Explain quantum computing in detail with examples",
            identity=req.identity,
            plan=req.plan,
        )
        resp = await chat(chat_req)
        results.append({"cost_usd": resp.cost_usd, "model": resp.model_used})
        if req.delay_ms > 0 and i < req.requests_count - 1:
            await asyncio.sleep(req.delay_ms / 1000)

    total_cost = sum(r["cost_usd"] for r in results)
    return {
        "simulated_requests": len(results),
        "total_cost_usd": round(total_cost, 6),
        "identity": req.identity,
        "source": "simulated",
    }


# ---------------------------------------------------------------------------
# Dashboard API endpoints
# ---------------------------------------------------------------------------

@app.get("/api/spend")
async def api_spend():
    """Current spend summary for the dashboard."""
    policy = load_policy()
    window = policy.get("thresholds", {}).get("window_seconds", 60)
    summary = get_spend_summary(window)
    summary["threshold_usd_hr"] = policy.get("thresholds", {}).get("spend_usd_per_hr", 50)
    summary["is_spike"] = summary["cost_per_hr_usd"] > summary["threshold_usd_hr"]
    return summary


@app.get("/api/proposals")
async def api_proposals():
    """List all proposals."""
    return list_proposals()


@app.get("/api/proposal/latest")
async def api_latest_proposal():
    """Get the latest proposal."""
    p = get_latest_proposal()
    if not p:
        return {"status": "none"}
    return p


@app.post("/api/approve/{proposal_id}/{tier_name}")
async def api_approve(proposal_id: str, tier_name: str, confirm_env: str | None = None):
    """Proxy approval to the isolated executor process."""
    params = {"confirm_env": confirm_env} if confirm_env else {}
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(
                f"{EXECUTOR_URL}/api/approve/{proposal_id}/{tier_name}",
                params=params,
            )
        return JSONResponse(status_code=resp.status_code, content=resp.json())
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Executor service unreachable at {EXECUTOR_URL}: {e}",
        )


@app.get("/api/audit")
async def api_audit():
    """Return recent audit log entries."""
    from app.shared import AUDIT_LOG, read_jsonl
    entries = read_jsonl(AUDIT_LOG)
    return {"entries": list(reversed(entries[-50:]))}


@app.post("/api/reject/{proposal_id}")
async def api_reject(proposal_id: str):
    """Reject a proposal."""
    from app.shared import audit
    import json
    # Mark proposal as rejected
    proposals = list_proposals()
    for p in proposals:
        if p.get("id") == proposal_id:
            p["status"] = "rejected"
            path = PROPOSALS_DIR / f"{proposal_id}.json"
            with open(path, "w") as f:
                json.dump(p, f, indent=2)
            audit("reject", {"proposal_id": proposal_id})
            return {"status": "rejected", "proposal_id": proposal_id}
    raise HTTPException(status_code=404, detail="Proposal not found")


@app.post("/api/rollback/{proposal_id}")
async def api_rollback(proposal_id: str):
    """Proxy rollback to the isolated executor process."""
    try:
        async with httpx.AsyncClient(timeout=60) as client:
            resp = await client.post(f"{EXECUTOR_URL}/api/rollback/{proposal_id}")
        return JSONResponse(status_code=resp.status_code, content=resp.json())
    except httpx.RequestError as e:
        raise HTTPException(
            status_code=503,
            detail=f"Executor service unreachable at {EXECUTOR_URL}: {e}",
        )


@app.get("/api/events")
async def api_events():
    """Recent telemetry events for the dashboard."""
    events = get_recent_events(300)  # Last 5 minutes
    return {"events": events[-200:]}  # Cap at 200


@app.get("/api/prices")
async def api_prices():
    """Return the price table."""
    return load_prices()


@app.post("/api/clear-telemetry")
async def api_clear_telemetry():
    """Clear telemetry data (for demo resets)."""
    clear_telemetry()
    # Also clear the JSONL file
    from app.shared import TELEMETRY_STORE
    if TELEMETRY_STORE.exists():
        TELEMETRY_STORE.unlink()
    return {"status": "cleared"}


@app.post("/api/agent/trigger")
async def api_trigger_agent():
    """Manually trigger the agent cycle."""
    try:
        result = await asyncio.to_thread(run_agent_cycle)
        return result or {"status": "no_action"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/health")
async def health():
    return {"status": "ok", "provider": MODEL_PROVIDER}


# ---------------------------------------------------------------------------
# Serve the dashboard (static files)
# ---------------------------------------------------------------------------
import pathlib
_dashboard_dir = pathlib.Path(__file__).resolve().parent.parent / "dashboard" / "dist"
if _dashboard_dir.exists():
    app.mount("/", StaticFiles(directory=str(_dashboard_dir), html=True), name="dashboard")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=PORT)
