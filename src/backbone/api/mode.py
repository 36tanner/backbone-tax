"""The owner's side of a mode: what needs you (in one request), who the mode is for, how much it does on
its own, light predictions, and taking your knowledge with you."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from starlette.responses import JSONResponse, PlainTextResponse, Response

from backbone.api.routes import hub_of, principal, require_admin
from backbone.services import insights
from backbone.services import knowledge as knowledge_svc
from backbone.services import needs as needs_svc
from backbone.services import profiles as profiles_svc
from backbone.services import tasks as tasks_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.errors import HubError

router = APIRouter(prefix="/api/v1")

IMPORT_MAX_BYTES = 300 * 1024 * 1024


@router.get("/needs")
async def needs(request: Request) -> dict[str, Any]:
    """Everything Needs you shows, worked out once: your tasks and reviews, questions for you, stuck work
    (with why), answers to check, and agents' posts waiting to go out."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        return await needs_svc.needs(s, actor.workspace_id)


@router.get("/needs/counts")
async def needs_counts(request: Request) -> dict[str, dict[str, int]]:
    """How many things need you in each of your modes."""
    require_admin(request)
    async with hub_of(request).db.session() as s:
        modes = [w.id for w in await workspaces_svc.list_workspaces(s, principal(request).user_id)]
        return {"counts": await needs_svc.counts(s, modes)}


# ---- who the mode is for, and how much it does on its own -------------------------------------------


class ProfileIn(BaseModel):
    profile: str = Field(description="student, trades, quant, software, business or personal")


class AutonomyIn(BaseModel):
    autonomy: str = Field(description="ask (Ask me first), routine (Handle the routine) or more (Run with it)")


@router.get("/mode/settings")
async def mode_settings(request: Request) -> dict[str, Any]:
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        mode = await workspaces_svc.get_row(s, actor.workspace_id)
        return {**profiles_svc.describe(mode), **profiles_svc.catalogue()}


@router.put("/mode/profile")
async def set_profile(body: ProfileIn, request: Request) -> dict[str, Any]:
    """Pick who this mode is for. Adds that profile's starter playbooks and standing orders you don't have."""
    actor = require_admin(request)
    hub = hub_of(request)
    async with hub.db.session() as s:
        return await profiles_svc.apply_profile(s, hub.settings, actor.workspace_id, body.profile)


@router.put("/mode/autonomy")
async def set_autonomy(body: AutonomyIn, request: Request) -> dict[str, Any]:
    actor = require_admin(request)
    hub = hub_of(request)
    async with hub.db.session() as s:
        return await profiles_svc.set_autonomy(s, hub.settings, actor.workspace_id, body.autonomy)


# ---- predictions ------------------------------------------------------------------------------------


@router.get("/insights/suggest-owner")
async def suggest_owner(request: Request, text: str = Query(..., max_length=2000)) -> dict[str, Any]:
    """Who usually takes a task like this, from the tasks each agent finished."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        return await insights.suggest_owner(s, actor.workspace_id, text)


@router.get("/insights/spend")
async def spend(request: Request) -> dict[str, Any]:
    """Daily spend for four weeks, the recent pace, and where this month lands at that pace."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        return await insights.spend_forecast(s, actor.workspace_id)


@router.get("/insights/pace")
async def pace(request: Request) -> dict[str, list[dict[str, Any]]]:
    """How long each agent usually takes to finish a task."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        paces = await insights.paces(s, actor.workspace_id)
        return {"agents": [p.out() for p in sorted(paces.values(), key=lambda p: -p.samples)]}


@router.get("/tasks/{task_id}/eta")
async def task_eta(task_id: int, request: Request) -> dict[str, Any]:
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        task = await tasks_svc.get_task_row(s, actor.workspace_id, task_id)
        return {"eta": await insights.task_eta(s, actor.workspace_id, task)}


# ---- take your knowledge with you ---------------------------------------------------------------------


@router.get("/export")
async def export(
    request: Request,
    modes: str = Query("current", description="current, or all of your modes"),
    threads: bool = Query(False, description="Include every thread's messages (bigger file)."),
) -> Response:
    """Download this mode (or all your modes) as one file you can import anywhere."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        ids = (
            [w.id for w in await workspaces_svc.list_workspaces(s, principal(request).user_id)]
            if modes == "all"
            else [actor.workspace_id]
        )
        pack = await knowledge_svc.export_pack(s, ids, threads=threads)
    name = "backbone-export.json" if modes == "all" else f"backbone-{actor.workspace_id}.json"
    return Response(
        json.dumps(pack, ensure_ascii=False, indent=1),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get("/export/brief")
async def export_brief(request: Request) -> PlainTextResponse:
    """A short briefing about you and your work, to paste into any AI's memory or instructions."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        text = await knowledge_svc.brief(s, actor.workspace_id)
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")


@router.post("/import")
async def import_knowledge(request: Request, mode_index: int = Query(0, ge=0, le=50)) -> JSONResponse:
    """Import a Backbone export, or a ChatGPT or Claude data export (the zip, or its conversations.json),
    into this mode. Send the file as the request body."""
    actor = require_admin(request)
    hub = hub_of(request)
    size = 0
    with tempfile.NamedTemporaryFile(prefix="import-", dir=_tmp_dir(hub.settings.data_dir), delete=True) as tmp:
        async for chunk in request.stream():
            size += len(chunk)
            if size > IMPORT_MAX_BYTES:
                return JSONResponse({"detail": "That file is over 300 MB."}, status_code=413)
            tmp.write(chunk)
        tmp.flush()
        if not size:
            return JSONResponse({"detail": "The upload was empty."}, status_code=400)
        try:
            parsed = await asyncio.to_thread(knowledge_svc.parse_upload, Path(tmp.name), mode_index)
        except HubError as e:
            return JSONResponse({"detail": e.message}, status_code=e.status_code)
    async with hub.db.session() as s:
        result = await knowledge_svc.import_parsed(s, actor.workspace_id, parsed)
    return JSONResponse(result)


def _tmp_dir(data_dir: Path) -> Path:
    path = Path(data_dir) / "tmp"
    path.mkdir(parents=True, exist_ok=True)
    return path
