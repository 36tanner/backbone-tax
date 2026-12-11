"""Threads, messages, mentions, read cursors and the inbox. Everything is scoped to actor.workspace_id."""

from __future__ import annotations

import re
from collections.abc import Sequence

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Mention, Message, Participant, Task, Thread, utcnow
from backbone.schemas import (
    OPEN_STATUSES,
    OWNER_ID,
    Actor,
    Inbox,
    InboxThread,
    MessageOut,
    PostResult,
    ThreadList,
    ThreadOut,
    ThreadView,
)
from backbone.services import agents as agents_svc
from backbone.services.common import (
    MAX_BODY,
    clamp,
    ensure_participant,
    mentions_for,
    message_out,
    participants_for,
    task_out,
    thread_out,
)
from backbone.services.errors import Invalid, NotFound
from backbone.services.events import Event, emit

MENTION_RE = re.compile(r"(?<![\w@./])@([a-z0-9][a-z0-9_-]{0,63})", re.IGNORECASE)
CODE_RE = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
BROADCAST = {"all", "everyone"}
PRIORITY_RANK = {"urgent": 0, "high": 1, "normal": 2, "low": 3}


async def resolve_mentions(session: AsyncSession, actor: Actor, body: str, explicit: Sequence[str] = ()) -> list[str]:
    """@ids in the body (outside code) plus explicit ids. Unknown explicit ids are an error."""
    known = await agents_svc.active_ids(session, actor.workspace_id)
    explicit_ids = [agents_svc.normalize_id(m) for m in explicit if m and m.strip()]
    unknown = [m for m in explicit_ids if m not in known and m not in BROADCAST]
    if unknown:
        raise Invalid(f"Unknown agent(s): {', '.join(unknown)}. Registered: {', '.join(sorted(known))}.")
    found = [m.lower() for m in MENTION_RE.findall(CODE_RE.sub(" ", body))]
    result: set[str] = set()
    for m in [*found, *explicit_ids]:
        if m in BROADCAST:
            result |= known
        elif m in known:
            result.add(m)
    result.discard(actor.id)
    return sorted(result)


async def get_thread(session: AsyncSession, ws: str, thread_id: int) -> Thread:
    thread = await session.get(Thread, thread_id)
    if thread is None or thread.workspace_id != ws:
        raise NotFound(f"Thread {thread_id} not found. Call list_threads to see threads.")
    return thread


async def create_thread(session: AsyncSession, actor: Actor, title: str) -> Thread:
    title = " ".join(title.split())[:200]
    if not title:
        raise Invalid("A new thread needs a title.")
    thread = Thread(workspace_id=actor.workspace_id, title=title, created_by=actor.id)
    session.add(thread)
    await session.flush()
    # The owner sees every thread in the console, so they join each one from the start.
    await ensure_participant(session, actor.workspace_id, thread.id, OWNER_ID, 0)
    return thread


async def post_message(
    session: AsyncSession,
    actor: Actor,
    body: str,
    *,
    thread_id: int | None = None,
    title: str | None = None,
    mentions: Sequence[str] = (),
    reply_to: int | None = None,
    kind: str = "message",
    task_id: int | None = None,
    idempotency_key: str | None = None,
) -> PostResult:
    ws = actor.workspace_id
    body = (body or "").strip()
    if not body:
        raise Invalid("Message body is empty.")
    if len(body) > MAX_BODY:
        raise Invalid(f"Message is {len(body)} chars; the limit is {MAX_BODY}. Put long material in share_context.")

    if idempotency_key:
        existing = (
            await session.execute(
                select(Message).where(
                    Message.workspace_id == ws,
                    Message.author_id == actor.id,
                    Message.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            thread = await get_thread(session, ws, existing.thread_id)
            mentioned = (await mentions_for(session, [existing.id])).get(existing.id, [])
            return PostResult(
                message=message_out(existing, mentioned), thread_id=thread.id, thread_title=thread.title, duplicate=True
            )

    created = False
    if thread_id is None:
        if not title:
            raise Invalid("Pass thread_id to reply in an existing thread, or a title to start a new one.")
        thread = await create_thread(session, actor, title)
        created = True
    else:
        thread = await get_thread(session, ws, thread_id)
        if thread.status == "archived":
            thread.status = "open"

    if reply_to is not None:
        parent = await session.get(Message, reply_to)
        if parent is None or parent.thread_id != thread.id:
            raise Invalid(f"reply_to {reply_to} is not a message in thread {thread.id}.")

    mentioned = await resolve_mentions(session, actor, body, mentions)
    msg = Message(
        workspace_id=ws,
        thread_id=thread.id,
        author_id=actor.id,
        kind=kind,
        body=body,
        reply_to_id=reply_to,
        task_id=task_id,
        idempotency_key=idempotency_key or None,
    )
    session.add(msg)
    await session.flush()
    session.add_all([Mention(message_id=msg.id, agent_id=a, workspace_id=ws) for a in mentioned])
    await ensure_participant(session, ws, thread.id, actor.id, msg.id)
    for agent_id in mentioned:
        # A newly mentioned agent starts unread at this message; earlier history stays readable.
        await ensure_participant(session, ws, thread.id, agent_id, msg.id - 1)
    thread.updated_at = utcnow()
    thread.last_message_id = msg.id
    await session.flush()

    members = (await participants_for(session, [thread.id])).get(thread.id, [])
    recipients = sorted(set(members) - {actor.id})
    emit(
        session,
        Event(
            "message.created",
            ws,
            {
                "thread_id": thread.id,
                "message_id": msg.id,
                "author": actor.id,
                "kind": kind,
                "task_id": task_id,
                "mentions": list(mentioned),
            },
            notify=frozenset(recipients),
        ),
    )
    return PostResult(
        message=message_out(msg, mentioned),
        thread_id=thread.id,
        thread_title=thread.title,
        created_thread=created,
        delivered_to=recipients,
    )


async def replies_after(
    session: AsyncSession, actor: Actor, thread_id: int, after_id: int, limit: int = 20
) -> list[MessageOut]:
    """Messages from others in a thread after a given message (used by post_message's wait_for_reply)."""
    rows = list(
        (
            await session.execute(
                select(Message)
                .where(
                    Message.workspace_id == actor.workspace_id,
                    Message.thread_id == thread_id,
                    Message.id > after_id,
                    Message.author_id != actor.id,
                )
                .order_by(Message.id)
                .limit(limit)
            )
        ).scalars()
    )
    if rows:
        await _advance_cursor(session, thread_id, actor.id, rows[-1].id)
    mentioned = await mentions_for(session, [m.id for m in rows])
    return [message_out(m, mentioned.get(m.id, [])) for m in rows]


async def _unread_counts(session: AsyncSession, actor: Actor, thread_ids: list[int] | None = None) -> dict[int, int]:
    q = (
        select(Message.thread_id, func.count())
        .join(Participant, and_(Participant.thread_id == Message.thread_id, Participant.agent_id == actor.id))
        .where(
            Participant.workspace_id == actor.workspace_id,
            Message.id > Participant.last_read_id,
            Message.author_id != actor.id,
        )
        .group_by(Message.thread_id)
    )
    if thread_ids is not None:
        q = q.where(Message.thread_id.in_(thread_ids))
    return dict((await session.execute(q)).all())


async def list_threads(
    session: AsyncSession,
    actor: Actor,
    *,
    status: str | None = "open",
    mine: bool = False,
    query: str | None = None,
    limit: int | None = 50,
) -> ThreadList:
    q = (
        select(Thread)
        .where(Thread.workspace_id == actor.workspace_id)
        .order_by(Thread.updated_at.desc())
        .limit(clamp(limit, 50))
    )
    if status and status != "all":
        q = q.where(Thread.status == status)
    if mine:
        q = q.join(Participant, and_(Participant.thread_id == Thread.id, Participant.agent_id == actor.id))
    if query:
        q = q.where(func.lower(Thread.title).contains(query.lower(), autoescape=True))
    threads = (await session.execute(q)).scalars().all()
    ids = [t.id for t in threads]
    members = await participants_for(session, ids)
    unread = await _unread_counts(session, actor, ids)
    last_ids = [t.last_message_id for t in threads if t.last_message_id]
    last = {m.id: m for m in (await session.execute(select(Message).where(Message.id.in_(last_ids)))).scalars()}
    return ThreadList(
        threads=[
            thread_out(t, members.get(t.id, []), unread.get(t.id, 0), last.get(t.last_message_id or -1))
            for t in threads
        ]
    )


async def _advance_cursor(session: AsyncSession, thread_id: int, agent_id: str, up_to: int) -> None:
    part = await session.get(Participant, (thread_id, agent_id))
    if part is not None and up_to > part.last_read_id:
        part.last_read_id = up_to
        # Lets the console update unread badges and "seen by" without polling.
        emit(session, Event("thread.read", part.workspace_id, {"thread_id": thread_id, "agent_id": agent_id}))


async def read_thread(
    session: AsyncSession,
    actor: Actor,
    thread_id: int,
    *,
    after_id: int | None = None,
    limit: int | None = 50,
    mark_read: bool = True,
) -> ThreadView:
    thread = await get_thread(session, actor.workspace_id, thread_id)
    n = clamp(limit, 50)
    q = select(Message).where(Message.thread_id == thread_id)
    if after_id is not None:
        rows = list((await session.execute(q.where(Message.id > after_id).order_by(Message.id).limit(n + 1))).scalars())
        has_more = len(rows) > n
        rows = rows[:n]
    else:
        rows = list((await session.execute(q.order_by(Message.id.desc()).limit(n + 1))).scalars())
        has_more = len(rows) > n
        rows = list(reversed(rows[:n]))
    if mark_read and rows:
        await _advance_cursor(session, thread_id, actor.id, rows[-1].id)
        await session.flush()
    mentioned = await mentions_for(session, [m.id for m in rows])
    cursors = dict(
        (
            await session.execute(
                select(Participant.agent_id, Participant.last_read_id).where(Participant.thread_id == thread_id)
            )
        ).all()
    )
    unread = (await _unread_counts(session, actor, [thread_id])).get(thread_id, 0)
    tasks = (await session.execute(select(Task).where(Task.thread_id == thread_id).order_by(Task.id))).scalars()

    def out(m: Message) -> MessageOut:
        o = message_out(m, mentioned.get(m.id, []))
        o.read_by = sorted(a for a, cur in cursors.items() if a != m.author_id and cur >= m.id)
        return o

    return ThreadView(
        thread=thread_out(thread, list(cursors), unread),
        messages=[out(m) for m in rows],
        has_more=has_more,
        tasks=[task_out(t) for t in tasks],
    )


async def mark_read(session: AsyncSession, actor: Actor, thread_id: int, up_to_id: int | None = None) -> ThreadOut:
    thread = await get_thread(session, actor.workspace_id, thread_id)
    target = up_to_id if up_to_id is not None else (thread.last_message_id or 0)
    await _advance_cursor(session, thread_id, actor.id, target)
    return thread_out(thread)


async def update_thread(
    session: AsyncSession, actor: Actor, thread_id: int, *, title: str | None = None, status: str | None = None
) -> ThreadOut:
    thread = await get_thread(session, actor.workspace_id, thread_id)
    if title is not None:
        clean = " ".join(title.split())[:200]
        if not clean:
            raise Invalid("Title can't be empty.")
        thread.title = clean
    if status is not None:
        if status not in ("open", "archived"):
            raise Invalid("status must be 'open' or 'archived'.")
        thread.status = status
    emit(session, Event("thread.updated", actor.workspace_id, {"thread_id": thread_id}))
    return thread_out(thread)


async def open_tasks_for(session: AsyncSession, actor: Actor) -> list[Task]:
    rows = (
        (
            await session.execute(
                select(Task).where(
                    Task.workspace_id == actor.workspace_id,
                    Task.owner_id == actor.id,
                    Task.status.in_(OPEN_STATUSES),
                )
            )
        )
        .scalars()
        .all()
    )
    return sorted(rows, key=lambda t: (PRIORITY_RANK.get(t.priority, 9), t.id))


async def unread_total(session: AsyncSession, actor: Actor) -> int:
    return sum((await _unread_counts(session, actor)).values())


async def inbox(session: AsyncSession, actor: Actor, *, limit: int | None = 50, mark_read: bool = True) -> Inbox:
    """Unread messages in every thread you belong to, oldest first, plus your open tasks."""
    n = clamp(limit, 50)
    rows = list(
        (
            await session.execute(
                select(Message)
                .join(Participant, and_(Participant.thread_id == Message.thread_id, Participant.agent_id == actor.id))
                .where(
                    Participant.workspace_id == actor.workspace_id,
                    Message.id > Participant.last_read_id,
                    Message.author_id != actor.id,
                )
                .order_by(Message.id)
                .limit(n)
            )
        ).scalars()
    )
    total = await unread_total(session, actor)
    mentioned = await mentions_for(session, [m.id for m in rows])

    grouped: dict[int, list[Message]] = {}
    for m in rows:
        grouped.setdefault(m.thread_id, []).append(m)
    titles = dict((await session.execute(select(Thread.id, Thread.title).where(Thread.id.in_(list(grouped))))).all())
    if mark_read:
        for tid, msgs in grouped.items():
            await _advance_cursor(session, tid, actor.id, msgs[-1].id)

    tasks = await open_tasks_for(session, actor)
    if rows:
        more = total - len(rows)
        if not mark_read:
            hint = "Messages left unread (mark_read=false)."
        elif more > 0:
            hint = f"{more} more unread; call check_inbox again."
        else:
            hint = "Reply with post_message(thread_id=...). These messages are now marked read."
    elif tasks:
        hint = "No unread messages. You have open tasks: work on them, then update_task with status and output."
    else:
        hint = "Nothing new. Call check_inbox(wait_seconds=30) to wait for messages."
    return Inbox(
        you=actor.id,
        unread_count=total,
        threads=[
            InboxThread(
                thread_id=tid,
                title=titles.get(tid, ""),
                messages=[message_out(m, mentioned.get(m.id, [])) for m in msgs],
            )
            for tid, msgs in grouped.items()
        ],
        mentions_you=[m.id for m in rows if actor.id in mentioned.get(m.id, [])],
        open_tasks=[task_out(t) for t in tasks],
        hint=hint,
    )
