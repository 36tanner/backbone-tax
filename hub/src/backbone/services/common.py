"""Helpers shared by the services: row-to-schema conversion, participants, limits."""

from __future__ import annotations

from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import ContextEntry, Mention, Message, Participant, Task, TaskEvent, Thread
from backbone.schemas import ContextOut, MessageOut, TaskEventOut, TaskOut, ThreadOut

MAX_BODY = 100_000
MAX_LIMIT = 200


def clamp(value: int | None, default: int, maximum: int = MAX_LIMIT) -> int:
    if value is None:
        return default
    return max(1, min(int(value), maximum))


def message_out(m: Message, mentions: Iterable[str] = ()) -> MessageOut:
    return MessageOut(
        id=m.id,
        thread_id=m.thread_id,
        author=m.author_id,
        kind=m.kind,
        body=m.body,
        mentions=sorted(mentions),
        reply_to=m.reply_to_id,
        task_id=m.task_id,
        created_at=m.created_at,
    )


def thread_out(t: Thread, participants: Iterable[str] = (), unread: int = 0, last: Message | None = None) -> ThreadOut:
    return ThreadOut(
        id=t.id,
        title=t.title,
        status=t.status,
        created_by=t.created_by,
        created_at=t.created_at,
        updated_at=t.updated_at,
        participants=sorted(participants),
        unread=unread,
        last_message=(last.body[:160] if last else None),
        last_author=(last.author_id if last else None),
    )


def task_out(t: Task) -> TaskOut:
    return TaskOut(
        id=t.id,
        title=t.title,
        status=t.status,
        priority=t.priority,
        owner=t.owner_id,
        created_by=t.created_by,
        thread_id=t.thread_id,
        required_output=t.required_output,
        output=t.output,
        description=t.description,
        parent_id=t.parent_id,
        due_at=t.due_at,
        version=t.version,
        created_at=t.created_at,
        updated_at=t.updated_at,
        completed_at=t.completed_at,
    )


def task_event_out(e: TaskEvent) -> TaskEventOut:
    return TaskEventOut(
        id=e.id,
        actor=e.actor_id,
        type=e.type,
        from_value=e.from_value,
        to_value=e.to_value,
        note=e.note,
        created_at=e.created_at,
    )


def context_out(c: ContextEntry, max_chars: int | None = None) -> ContextOut:
    content = c.content
    truncated = max_chars is not None and len(content) > max_chars
    return ContextOut(
        id=c.id,
        scope=c.scope,
        key=c.key,
        title=c.title,
        content=content[:max_chars] if truncated else content,
        tags=list(c.tags or []),
        author=c.author_id,
        version=c.version,
        created_at=c.created_at,
        updated_at=c.updated_at,
        truncated=truncated,
    )


async def mentions_for(session: AsyncSession, message_ids: list[int]) -> dict[int, list[str]]:
    if not message_ids:
        return {}
    rows = await session.execute(
        select(Mention.message_id, Mention.agent_id).where(Mention.message_id.in_(message_ids))
    )
    out: dict[int, list[str]] = {}
    for mid, aid in rows:
        out.setdefault(mid, []).append(aid)
    return out


async def participants_for(session: AsyncSession, thread_ids: list[int]) -> dict[int, list[str]]:
    if not thread_ids:
        return {}
    rows = await session.execute(
        select(Participant.thread_id, Participant.agent_id).where(Participant.thread_id.in_(thread_ids))
    )
    out: dict[int, list[str]] = {}
    for tid, aid in rows:
        out.setdefault(tid, []).append(aid)
    return out


async def ensure_participant(
    session: AsyncSession, workspace_id: str, thread_id: int, agent_id: str, last_read_id: int
) -> None:
    """Add agent to the thread with the given read cursor; leave an existing membership alone."""
    values = {
        "thread_id": thread_id,
        "agent_id": agent_id,
        "workspace_id": workspace_id,
        "last_read_id": max(last_read_id, 0),
    }
    dialect = session.bind.dialect.name
    if dialect == "postgresql":
        stmt = pg_insert(Participant).values(**values).on_conflict_do_nothing()
    elif dialect == "sqlite":
        stmt = sqlite_insert(Participant).values(**values).on_conflict_do_nothing()
    else:  # pragma: no cover - other dialects
        if await session.get(Participant, (thread_id, agent_id)):
            return
        session.add(Participant(**values))
        await session.flush()
        return
    await session.execute(stmt)
