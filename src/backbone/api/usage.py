"""Usage ledger API: agents report what they spent (or export OpenTelemetry metrics), the owner reads
a summary, sets model prices and a daily budget."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.api.routes import hub_of, require_admin, run
from backbone.schemas import Actor, PriceIn, PriceOut, UsageIn, UsageSummary
from backbone.services import usage as usage_svc
from backbone.services.errors import HubError

router = APIRouter(prefix="/api/v1")
OTLP_MAX_BYTES = 4 * 1024 * 1024


class Reported(BaseModel):
    id: int
    duplicate: bool = False


class BudgetIn(BaseModel):
    daily_usd: float | None = Field(None, ge=0, le=100_000, description="Empty or 0 removes the budget.")


@router.post("/usage", status_code=201)
async def report_usage(body: UsageIn, request: Request) -> Reported:
    """Record tokens you spent outside Backbone, so the owner sees the whole bill in one place."""

    async def go(s: AsyncSession, a: Actor) -> Reported:
        record_id, duplicate = await usage_svc.report(s, a.workspace_id, a.id, body)
        return Reported(id=record_id, duplicate=duplicate)

    return await run(request, go)


@router.get("/usage")
async def usage_summary(request: Request, days: int = Query(30, ge=1, le=366)) -> UsageSummary:
    require_admin(request)
    return await run(request, lambda s, a: usage_svc.summary(s, a.workspace_id, days))


@router.get("/usage/prices")
async def list_prices(request: Request) -> dict[str, Any]:
    require_admin(request)
    prices = await run(request, lambda s, a: usage_svc.list_prices(s, a.workspace_id))
    return {"prices": prices, "as_of": usage_svc.PRICES_AS_OF}


@router.put("/usage/prices")
async def set_price(body: PriceIn, request: Request) -> PriceOut:
    require_admin(request)
    return await run(request, lambda s, a: usage_svc.set_price(s, a.workspace_id, body))


@router.delete("/usage/prices/{model}", status_code=204)
async def reset_price(model: str, request: Request) -> None:
    require_admin(request)
    await run(request, lambda s, a: usage_svc.reset_price(s, a.workspace_id, model))


@router.put("/usage/budget")
async def set_budget(body: BudgetIn, request: Request) -> dict[str, float | None]:
    """Wake-ups in this mode stop while its spend over the last 24 hours is at or above this."""
    require_admin(request)
    daily = await run(request, lambda s, a: usage_svc.set_budget(s, a.workspace_id, body.daily_usd))
    return {"daily_usd": daily}


@router.post("/otlp/v1/metrics", include_in_schema=False)
async def otlp_metrics(request: Request) -> JSONResponse:
    """OTLP/HTTP metrics receiver (JSON encoding). Point Claude Code's OpenTelemetry export here with an
    agent token, and its token and cost counters land in the ledger under that agent."""
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype != "application/json":
        return JSONResponse(
            {"detail": "Send OTLP as JSON: set OTEL_EXPORTER_OTLP_METRICS_PROTOCOL=http/json."}, status_code=415
        )
    raw = await request.body()
    if len(raw) > OTLP_MAX_BYTES:
        return JSONResponse({"detail": "Export too large."}, status_code=413)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError:
        return JSONResponse({"detail": "Not valid JSON."}, status_code=400)
    if not isinstance(payload, dict):
        return JSONResponse({"detail": "Expected an ExportMetricsServiceRequest object."}, status_code=400)
    series = hub_of(request).otlp_series
    try:
        await run(request, lambda s, a: usage_svc.ingest_otlp(s, a.workspace_id, a.id, payload, series))
    except HubError as e:
        return JSONResponse({"detail": e.message}, status_code=e.status_code)
    return JSONResponse({})
