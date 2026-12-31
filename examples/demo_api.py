"""Small FastAPI service for exercising API Steward's OpenTelemetry pipeline."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import FastAPI, HTTPException, Query

app = FastAPI(title="API Steward demo payments API", version="1.0.0")


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/v1/payments")
async def get_payments(
    fail: bool = Query(default=False),
    delay_ms: int = Query(default=0, ge=0, le=2500),
) -> dict[str, Any]:
    """Return predictable local test traffic; never connects to a payment provider."""
    if delay_ms:
        await asyncio.sleep(delay_ms / 1000)
    if fail:
        raise HTTPException(status_code=503, detail="Synthetic demo failure")
    return {"items": [], "source": "local-demo", "status": "ok"}
