"""Auto-answers: questions for the owner checked against the standing orders, and the owner's undo.

The checking itself (one Claude call per question) lives in backbone.answerer; this module is the
storage, the console's list, and the owner's Looks right / Undo.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import timedelta

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.config import Settings
from backbone.db.models import AutoAnswer, ContextEntry, Message, Thread, Workspace, utcnow
from backbone.schemas import OWNER_ID, Actor, AnswerList, AnswerOut, AnswerSettings, OrderRef
from backbone.services import accounts as accounts_svc
from backbone.services import threads as threads_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.errors import Invalid, NotFound
from backbone.services.events import Event, emit

STANDING_TAG = "decision"
PREVIEW_CHARS = 600
STATUSES = ("checking", "answered", "kept", "undone", "escalated", "failed")


def owner_in(ws: str) -> Actor:
    return Actor(workspace_id=ws, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


async def standing_orders(session: AsyncSession, ws: str, thread_id: int | None = None) -> list[ContextEntry]:
    """Every standing order this mode can read: its own global ones, those for this thread, and the
    global ones of modes it has a bridge to. Newest first."""
    sources = await workspaces_svc.sources_for(session, ws)
    scopes = ["global"] + ([f"thread:{thread_id}"] if thread_id else [])
    visible = and_(ContextEntry.workspace_id == ws, ContextEntry.scope.in_(scopes))
    if sources:
        visible = or_(visible, and_(ContextEntry.workspace_id.in_(sources), ContextEntry.scope == "global"))
    q = select(ContextEntry).where(visible).order_by(ContextEntry.updated_at.desc()).limit(500)
    rows = await session.scalars(q)
    return [r for r in rows if STANDING_TAG in (r.tags or [])]


async def get_settings(session: AsyncSession, settings: Settings, ws: str) -> AnswerSettings:
    mode = await session.get(Workspace, ws)
    if mode is None:
        raise NotFound(f"Mode '{ws}' not found.")
    week = utcnow() - timedelta(days=7)
    counts = dict(
        (
            await session.execute(
                select(AutoAnswer.status, func.count())
                .where(AutoAnswer.workspace_id == ws, AutoAnswer.created_at >= week)
                .group_by(AutoAnswer.status)
            )
        ).all()
    )
    return AnswerSettings(
        enabled=mode.auto_answer,
        available=bool((await accounts_svc.provider_keys(session, settings, ws)).anthropic),
        model=settings.auto_answer_model,
        orders=len(await standing_orders(session, ws)),
        answered_7d=counts.get("answered", 0) + counts.get("kept", 0) + counts.get("undone", 0),
        escalated_7d=counts.get("escalated", 0),
    )


async def set_enabled(session: AsyncSession, settings: Settings, ws: str, enabled: bool) -> AnswerSettings:
    mode = await session.get(Workspace, ws)
    if mode is None:
        raise NotFound(f"Mode '{ws}' not found.")
    mode.auto_answer = enabled
    emit(session, Event("answers.updated", ws, {"enabled": enabled}))
    await session.flush()
    return await get_settings(session, settings, ws)


def _preview(text: str) -> str:
    return text if len(text) <= PREVIEW_CHARS else text[: PREVIEW_CHARS - 1].rstrip() + "…"


def _ref(key: str, entry: ContextEntry | None) -> OrderRef:
    return OrderRef(key=key, id=entry.id if entry else None, title=entry.title if entry else "")


async def _outs(session: AsyncSession, ws: str, rows: Sequence[AutoAnswer]) -> list[AnswerOut]:
    msg_ids = {r.question_id for r in rows} | {r.answer_id for r in rows if r.answer_id}
    bodies = dict((await session.execute(select(Message.id, Message.body).where(Message.id.in_(msg_ids)))).all())
    titles = dict(
        (await session.execute(select(Thread.id, Thread.title).where(Thread.id.in_({r.thread_id for r in rows})))).all()
    )
    keys = {k for r in rows for k in r.order_keys}
    entries: dict[str, ContextEntry] = {}
    if keys:
        for e in await standing_orders(session, ws):
            if e.key in keys and e.key not in entries:
                entries[e.key] = e
    return [
        AnswerOut(
            id=r.id,
            thread_id=r.thread_id,
            thread_title=titles.get(r.thread_id, ""),
            question_id=r.question_id,
            question=_preview(bodies.get(r.question_id, "")),
            answer_id=r.answer_id,
            answer=_preview(bodies.get(r.answer_id, "")) if r.answer_id else "",
            asker=r.asker_id,
            status=r.status,  # type: ignore[arg-type]
            orders=[_ref(k, entries.get(k)) for k in r.order_keys],
            reason=r.reason,
            created_at=r.created_at,
            decided_at=r.decided_at,
        )
        for r in rows
    ]


async def list_answers(
    session: AsyncSession, ws: str, *, statuses: Sequence[str] = (), days: int = 30, limit: int = 100
) -> AnswerList:
    bad = set(statuses) - set(STATUSES)
    if bad:
        raise Invalid(f"Unknown status {sorted(bad)[0]!r}; use {', '.join(STATUSES)}.")
    q = select(AutoAnswer).where(
        AutoAnswer.workspace_id == ws, AutoAnswer.created_at >= utcnow() - timedelta(days=max(1, min(days, 365)))
    )
    if statuses:
        q = q.where(AutoAnswer.status.in_(statuses))
    rows = list(await session.scalars(q.order_by(AutoAnswer.id.desc()).limit(max(1, min(limit, 500)))))
    return AnswerList(answers=await _outs(session, ws, rows))


async def _answered(session: AsyncSession, ws: str, answer_id: int) -> AutoAnswer:
    row = await session.get(AutoAnswer, answer_id)
    if row is None or row.workspace_id != ws:
        raise NotFound(f"Auto-answer {answer_id} not found.")
    if row.status not in ("answered", "kept"):
        raise Invalid(f"Auto-answer {answer_id} is {row.status}; only an answer that went out can be changed.")
    return row


async def keep(session: AsyncSession, ws: str, answer_id: int) -> AnswerOut:
    """The owner looked and the answer was right."""
    row = await _answered(session, ws, answer_id)
    row.status = "kept"
    row.decided_at = utcnow()
    emit(session, Event("answers.updated", ws, {"answer_id": row.id, "status": row.status}))
    await session.flush()
    return (await _outs(session, ws, [row]))[0]


async def undo(session: AsyncSession, ws: str, answer_id: int) -> AnswerOut:
    """Take the answer back: tell the agent in the thread, and put the question back in front of the owner."""
    row = await _answered(session, ws, answer_id)
    await threads_svc.post_message(
        session,
        owner_in(ws),
        f"@{row.asker_id} Scratch that automatic answer. I'll answer this one myself, so hold off on it for now.",
        thread_id=row.thread_id,
        reply_to=row.answer_id,
        mentions=[row.asker_id],
    )
    row.status = "undone"
    row.decided_at = utcnow()
    emit(session, Event("answers.updated", ws, {"answer_id": row.id, "status": row.status}))
    await session.flush()
    return (await _outs(session, ws, [row]))[0]
