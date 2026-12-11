"""Auto-answers API: the owner turns them on per mode, reviews what went out, and keeps or undoes it."""

from __future__ import annotations

from fastapi import APIRouter, Query, Request

from backbone.api.routes import hub_of, require_admin, run
from backbone.schemas import AnswerList, AnswerOut, AnswerSettings, AnswerSettingsIn
from backbone.services import answers as answers_svc

router = APIRouter(prefix="/api/v1")


@router.get("/answers")
async def list_answers(
    request: Request,
    status: str = Query("", description="Comma-separated: answered, kept, undone, escalated, failed, checking."),
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(100, ge=1, le=500),
) -> AnswerList:
    require_admin(request)
    statuses = [x.strip() for x in status.split(",") if x.strip()]
    return await run(
        request, lambda s, a: answers_svc.list_answers(s, a.workspace_id, statuses=statuses, days=days, limit=limit)
    )


@router.get("/answers/settings")
async def answer_settings(request: Request) -> AnswerSettings:
    require_admin(request)
    settings = hub_of(request).settings
    return await run(request, lambda s, a: answers_svc.get_settings(s, settings, a.workspace_id))


@router.put("/answers/settings")
async def set_answer_settings(body: AnswerSettingsIn, request: Request) -> AnswerSettings:
    """Turn auto-answers on or off for the current mode."""
    require_admin(request)
    settings = hub_of(request).settings
    return await run(request, lambda s, a: answers_svc.set_enabled(s, settings, a.workspace_id, body.enabled))


@router.post("/answers/{answer_id}/keep")
async def keep_answer(answer_id: int, request: Request) -> AnswerOut:
    """The answer was right; take it off the review list."""
    require_admin(request)
    return await run(request, lambda s, a: answers_svc.keep(s, a.workspace_id, answer_id))


@router.post("/answers/{answer_id}/undo")
async def undo_answer(answer_id: int, request: Request) -> AnswerOut:
    """Take the answer back: the agent is told in the thread, and the question comes back to you."""
    require_admin(request)
    return await run(request, lambda s, a: answers_svc.undo(s, a.workspace_id, answer_id))
