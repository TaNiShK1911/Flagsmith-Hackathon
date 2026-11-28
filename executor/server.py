"""
TokenThrottle Executor Server — runs as a separate process on 127.0.0.1:8001.

Loads .env.executor (which holds FLAGSMITH_WRITE_API_KEY) so the main app/agent
process never has access to the write key.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

# Load executor-only credentials before importing executor.core
_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_ROOT / ".env.executor", override=True)

from executor.core import ExecutorError, execute_proposal, rollback_proposal  # noqa: E402

app = FastAPI(title="TokenThrottle Executor")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://127.0.0.1:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


@app.post("/api/approve/{proposal_id}/{tier_name}")
def api_approve(proposal_id: str, tier_name: str, confirm_env: str | None = None):
    """Apply an approved tier via Flagsmith CLI."""
    try:
        return execute_proposal(proposal_id, tier_name, confirm_env)
    except ExecutorError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "results": exc.results},
        )


@app.post("/api/rollback/{proposal_id}")
def api_rollback(proposal_id: str):
    """Rollback an approved or failed proposal via Flagsmith CLI."""
    try:
        return rollback_proposal(proposal_id)
    except ExecutorError as exc:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "results": exc.results},
        )


@app.get("/api/health")
def health():
    return {"status": "ok", "role": "executor"}


if __name__ == "__main__":
    import uvicorn

    port = int(os.getenv("EXECUTOR_PORT", "8001"))
    uvicorn.run(app, host="127.0.0.1", port=port)
