"""Tasks and handoffs. Every change is recorded in task_events and announced in the task's thread."""

from __future__ import annotations

from datetime import datetime
from typing import get_args

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Task, TaskEvent, utcnow
from backbone.schemas import (
    CLOSED_STATUSES,
    OPEN_STATUSES,
    Actor,
    TaskDetail,
    TaskList,
    TaskOut,
    TaskPriority,
    TaskStatus,
)
from backbone.services import agents as agents_svc
from backbone.services import threads as threads_svc
from backbone.services.common import clamp, task_event_out, task_out
from backbone.services.errors import Conflict, Invalid, NotFound
from backbone.services.events import Event, emit

STATUSES = set(get_args(TaskStatus))
PRIORITIES = set(get_args(TaskPriority))


async def get_task_row(session: AsyncSession, ws: str, task_id: int, lock: bool = False) -> Task:
    # lock: SELECT ... FOR UPDATE on Postgres, so concurrent claims/handoffs serialize. SQLite already
    # serializes writers (BEGIN IMMEDIATE) and ignores it.
    task = await session.get(Task, task_id, with_for_update=lock)
    if task is None or task.workspace_id != ws:
        raise NotFound(f"Task {task_id} not found. Call list_tasks to see tasks.")
    return task


def _check_version(task: Task, expected_version: int | None) -> None:
    if expected_version is not None and expected_version != task.version:
        raise Conflict(
            f"Task {task.id} changed since you read it (you had version {expected_version}, it is now "
            f"{task.version}: status '{task.status}', owner '{task.owner_id}'). Call get_task and retry."
        )


def _record(
    session: AsyncSession,
    task: Task,
    actor: Actor,
    type_: str,
    from_value: str | None = None,
    to_value: str | None = None,
    note: str = "",
) -> None:
    session.add(
        TaskEvent(
            workspace_id=task.workspace_id,
            task_id=task.id,
            actor_id=actor.id,
            type=type_,
            from_value=from_value,
            to_value=to_value,
            note=note,
        )
    )


def _notify(session: AsyncSession, task: Task, type_: str = "task.updated") -> None:
    targets = {task.created_by, *([task.owner_id] if task.owner_id else [])}
    emit(
        session,
        Event(
            type_,
            task.workspace_id,
            {"task_id": task.id, "thread_id": task.thread_id, "status": task.status, "owner": task.owner_id},
            notify=frozenset(targets),
        ),
    )


async def _announce(
    session: AsyncSession, actor: Actor, task: Task, body: str, kind: str, mentions: list[str | None]
) -> None:
    await threads_svc.post_message(
        session,
        actor,
        body,
        thread_id=task.thread_id,
        kind=kind,
        task_id=task.id,
        mentions=sorted({m for m in mentions if m and m != actor.id}),
    )


async def create_task(
    session: AsyncSession,
    actor: Actor,
    title: str,
    *,
    owner: str | None = None,
    required_output: str = "",
    description: str = "",
    thread_id: int | None = None,
    priority: str = "normal",
    due_at: datetime | None = None,
    parent_id: int | None = None,
    idempotency_key: str | None = None,
) -> TaskOut:
    ws = actor.workspace_id
    title = " ".join((title or "").split())[:200]
    if not title:
        raise Invalid("A task needs a title.")
    if priority not in PRIORITIES:
        raise Invalid(f"priority must be one of {sorted(PRIORITIES)}")
    if idempotency_key:
        existing = (
            await session.execute(
                select(Task).where(
                    Task.workspace_id == ws,
                    Task.created_by == actor.id,
                    Task.idempotency_key == idempotency_key,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            return task_out(existing)
    owner_id = None
    if owner:
        target = await agents_svc.get_agent(session, ws, owner)
        if target.kind == "integration":
            raise Invalid(f"@{target.id} is an integration: it posts events but can't take tasks.")
        if not target.is_active:
            raise Invalid(f"@{target.id} is paused by the owner. Pick someone else or ask them to resume it.")
        owner_id = target.id
    if parent_id is not None:
        await get_task_row(session, ws, parent_id)
    if thread_id is not None:
        thread = await threads_svc.get_thread(session, ws, thread_id)
    else:
        thread = await threads_svc.create_thread(session, actor, f"Task: {title}")

    task = Task(
        workspace_id=ws,
        title=title,
        description=(description or "").strip(),
        required_output=(required_output or "").strip(),
        status="todo",
        priority=priority,
        owner_id=owner_id,
        created_by=actor.id,
        thread_id=thread.id,
        parent_id=parent_id,
        due_at=due_at,
        idempotency_key=idempotency_key or None,
    )
    session.add(task)
    await session.flush()
    _record(session, task, actor, "created", to_value=owner_id, note=title)

    lines = [
        f"New task #{task.id}: **{task.title}**",
        f"Owner: {'@' + owner_id if owner_id else 'unassigned (anyone can claim it)'} · Priority: {priority}",
    ]
    if task.required_output:
        lines.append(f"\n**Required output:** {task.required_output}")
    if task.description:
        lines.append(f"\n{task.description}")
    await _announce(session, actor, task, "\n".join(lines), "task", [owner_id])
    _notify(session, task, "task.created")
    return task_out(task)


async def update_task(
    session: AsyncSession,
    actor: Actor,
    task_id: int,
    *,
    status: str | None = None,
    output: str | None = None,
    note: str | None = None,
    title: str | None = None,
    description: str | None = None,
    required_output: str | None = None,
    priority: str | None = None,
    due_at: datetime | None = None,
    expected_version: int | None = None,
) -> TaskOut:
    task = await get_task_row(session, actor.workspace_id, task_id, lock=True)
    _check_version(task, expected_version)
    note = (note or "").strip()
    changed: list[str] = []

    for field, value in (("title", title), ("description", description), ("required_output", required_output)):
        if value is None:
            continue
        clean = " ".join(value.split())[:200] if field == "title" else value.strip()
        if field == "title" and not clean:
            raise Invalid("Title can't be empty.")
        if clean != getattr(task, field):
            setattr(task, field, clean)
            changed.append(field)
    if priority is not None and priority != task.priority:
        if priority not in PRIORITIES:
            raise Invalid(f"priority must be one of {sorted(PRIORITIES)}")
        task.priority = priority
        changed.append("priority")
    if due_at is not None and due_at != task.due_at:
        task.due_at = due_at
        changed.append("due_at")
    if changed:
        _record(session, task, actor, "edited", note=", ".join(changed))

    if output is not None and output.strip() and output.strip() != (task.output or ""):
        task.output = output.strip()
        _record(session, task, actor, "output", note=task.output[:500])
        changed.append("output")

    old_status = task.status
    claimed = False
    if status is not None and status not in STATUSES:
        raise Invalid(f"status must be one of {sorted(STATUSES)}")
    if status == "in_progress":
        # Checked even when the task is already in progress: "start" on someone else's task is refused.
        if task.owner_id is None:
            # Claiming: the first agent to start an unassigned task owns it. The row lock (FOR UPDATE on
            # Postgres, BEGIN IMMEDIATE on SQLite) makes this atomic, so two agents never both get it.
            task.owner_id = actor.id
            claimed = True
            _record(session, task, actor, "claim", to_value=actor.id)
        elif task.owner_id != actor.id and not actor.is_admin:
            raise Conflict(f"Task {task.id} belongs to @{task.owner_id}. Ask them, or have it handed to you.")
    if status is not None and (status != old_status or claimed):
        if status == "done" and task.required_output and not (task.output or "").strip():
            raise Invalid(
                f'Task {task.id} requires output before it can be done: "{task.required_output}". '
                "Pass output=... with what you produced (or where it lives)."
            )
        if status in ("blocked", "failed") and not note:
            raise Invalid(f"Say why: pass note=... when setting status '{status}'.")
        task.status = status
        task.completed_at = utcnow() if status in CLOSED_STATUSES else None
        _record(session, task, actor, "status", from_value=old_status, to_value=status, note=note)
        changed.append("status")

    if not changed and not note:
        return task_out(task)

    task.version += 1
    task.updated_at = utcnow()
    await session.flush()

    ref = f"Task #{task.id} **{task.title}**"
    if "status" in changed:
        lines = [f"{ref}: {old_status} → **{task.status}** (by @{actor.id}{', claimed' if claimed else ''})"]
    elif "output" in changed:
        lines = [f"{ref}: output updated by @{actor.id}"]
    elif changed:
        lines = [f"{ref}: {', '.join(changed)} updated by @{actor.id}"]
    else:
        lines = [f"{ref}: note from @{actor.id}"]
    if note:
        lines.append(f"\n{note}")
    if "output" in changed or ("status" in changed and task.status in ("done", "review") and task.output):
        lines.append(f"\n**Output:**\n{task.output}")
    # Tell the creator about progress, and the owner when someone else changed their task.
    await _announce(session, actor, task, "\n".join(lines), "status", [task.created_by, task.owner_id])
    _notify(session, task)
    if "status" in changed and task.status == "done":
        from backbone.services import playbooks as playbooks_svc

        await playbooks_svc.advance(session, task)  # a playbook step may unblock the next ones
    return task_out(task)


async def handoff_task(
    session: AsyncSession,
    actor: Actor,
    task_id: int,
    to: str,
    note: str,
    *,
    required_output: str | None = None,
    status: str = "todo",
    expected_version: int | None = None,
) -> TaskOut:
    ws = actor.workspace_id
    task = await get_task_row(session, ws, task_id, lock=True)
    _check_version(task, expected_version)
    note = (note or "").strip()
    if not note:
        raise Invalid("A handoff needs a note: what was done, what is left, and where things are.")
    target = await agents_svc.get_agent(session, ws, to)
    if target.kind == "integration":
        raise Invalid(f"@{target.id} is an integration: it posts events but can't take tasks.")
    if not target.is_active:
        raise Invalid(f"@{target.id} is paused by the owner. Pick someone else or ask them to resume it.")
    if status not in OPEN_STATUSES:
        raise Invalid(f"A handed-off task stays open: status one of {list(OPEN_STATUSES)}.")
    if task.status in CLOSED_STATUSES:
        raise Invalid(f"Task {task.id} is {task.status}. Reopen it with update_task(status='todo') first.")

    previous = task.owner_id
    task.owner_id = target.id
    old_status = task.status
    task.status = status
    if required_output is not None and required_output.strip():
        task.required_output = required_output.strip()
    task.version += 1
    task.updated_at = utcnow()
    _record(session, task, actor, "handoff", from_value=previous, to_value=target.id, note=note)
    if old_status != status:
        _record(session, task, actor, "status", from_value=old_status, to_value=status)
    await session.flush()

    lines = [
        f"Handoff: task #{task.id} **{task.title}** "
        f"{'@' + previous if previous else 'unassigned'} → @{target.id} (status: {status})",
        f"\n{note}",
    ]
    if task.required_output:
        lines.append(f"\n**Required output:** {task.required_output}")
    await _announce(session, actor, task, "\n".join(lines), "handoff", [target.id])
    _notify(session, task)
    return task_out(task)


async def get_task(session: AsyncSession, ws: str, task_id: int) -> TaskDetail:
    task = await get_task_row(session, ws, task_id)
    events = (
        await session.execute(select(TaskEvent).where(TaskEvent.task_id == task_id).order_by(TaskEvent.id))
    ).scalars()
    return TaskDetail(**task_out(task).model_dump(), history=[task_event_out(e) for e in events])


async def list_tasks(
    session: AsyncSession,
    ws: str,
    *,
    owner: str | None = None,
    status: str | None = "open",
    created_by: str | None = None,
    thread_id: int | None = None,
    limit: int | None = 100,
) -> TaskList:
    q = select(Task).where(Task.workspace_id == ws).order_by(Task.updated_at.desc()).limit(clamp(limit, 100))
    if owner:
        q = (
            q.where(Task.owner_id.is_(None))
            if owner == "none"
            else q.where(Task.owner_id == agents_svc.normalize_id(owner))
        )
    if created_by:
        q = q.where(Task.created_by == agents_svc.normalize_id(created_by))
    if thread_id is not None:
        q = q.where(Task.thread_id == thread_id)
    if status and status != "all":
        wanted = list(OPEN_STATUSES) if status == "open" else [s.strip() for s in status.split(",")]
        bad = [s for s in wanted if s not in STATUSES]
        if bad:
            raise Invalid(f"Unknown status {bad}. Use 'open', 'all', or any of {sorted(STATUSES)}.")
        q = q.where(Task.status.in_(wanted))
    return TaskList(tasks=[task_out(t) for t in (await session.execute(q)).scalars()])
