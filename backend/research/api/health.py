from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter

router = APIRouter(prefix="/api", tags=["health"])
VERSION = "1.4.0"


@router.get("/health")
async def health() -> dict:
    """Liveness only: the process is up. Use /api/research/status to see whether keys are configured."""
    return {"status": "ok", "service": "un-nexus-ai", "version": VERSION, "time": datetime.now(timezone.utc).replace(microsecond=0).isoformat()}
