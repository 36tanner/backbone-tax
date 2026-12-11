"""Playbooks API: reusable task chains the owner runs with a goal and a crew."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backbone.api.routes import require_admin, run
from backbone.schemas import PlaybookIn, PlaybookList, PlaybookOut, PlaybookRunList, PlaybookRunOut, RunIn
from backbone.services import playbooks as playbooks_svc

router = APIRouter(prefix="/api/v1")


@router.get("/playbooks")
async def list_playbooks(request: Request) -> PlaybookList:
    return await run(request, lambda s, a: playbooks_svc.list_playbooks(s, a.workspace_id))


@router.post("/playbooks", status_code=201)
async def create_playbook(body: PlaybookIn, request: Request) -> PlaybookOut:
    require_admin(request)
    return await run(request, lambda s, a: playbooks_svc.save_playbook(s, a.workspace_id, body))


@router.get("/playbooks/{playbook_id}")
async def get_playbook(playbook_id: str, request: Request) -> PlaybookOut:
    return await run(request, lambda s, a: playbooks_svc.get_playbook(s, a.workspace_id, playbook_id))


@router.put("/playbooks/{playbook_id}")
async def update_playbook(playbook_id: str, body: PlaybookIn, request: Request) -> PlaybookOut:
    require_admin(request)
    return await run(request, lambda s, a: playbooks_svc.save_playbook(s, a.workspace_id, body, playbook_id))


@router.delete("/playbooks/{playbook_id}", status_code=204)
async def delete_playbook(playbook_id: str, request: Request) -> None:
    require_admin(request)
    await run(request, lambda s, a: playbooks_svc.delete_playbook(s, a.workspace_id, playbook_id))


@router.post("/playbooks/{playbook_id}/run", status_code=201)
async def run_playbook(playbook_id: str, body: RunIn, request: Request) -> PlaybookRunOut:
    """Start a run: a thread, and a task for every step that waits on nothing. Later steps start as
    the steps they wait on are done."""
    require_admin(request)
    return await run(request, lambda s, a: playbooks_svc.start_run(s, a, playbook_id, body))


@router.get("/playbook-runs")
async def list_runs(
    request: Request,
    status: str = Query("", description="Comma-separated: running, done, cancelled."),
    limit: int = Query(50, ge=1, le=200),
) -> PlaybookRunList:
    return await run(request, lambda s, a: playbooks_svc.list_runs(s, a.workspace_id, status, limit))


@router.post("/playbook-runs/{run_id}/cancel")
async def cancel_run(run_id: int, request: Request) -> PlaybookRunOut:
    require_admin(request)
    return await run(request, lambda s, a: playbooks_svc.cancel_run(s, a.workspace_id, run_id))
