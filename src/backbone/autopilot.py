"""The small amount of autonomy the dial allows: nudging agents that have gone quiet.

Every few minutes, in each mode set to "Handle the routine" or "Run with it", an in-progress task that's
been quiet longer than its agent usually takes gets a nudge in its thread, @mentioning the agent (which
wakes it, if it has a wake-up). "Routine" nudges once per task; "Run with it" nudges sooner and up to
three times. "Ask me first" never nudges. Each nudge is in the task's history.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Task, TaskEvent, Workspace, utcnow
from backbone.services import answers as answers_svc
from backbone.services import insights
from backbone.services import profiles as profiles_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger("backbone.autopilot")

CHECK_SECONDS = 600
MAX_NUDGES = {"routine": 1, "more": 3}


class Autopilot:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="backbone-autopilot")

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("autopilot check failed")

    async def check(self, now: datetime | None = None) -> int:
        """Nudge what needs nudging in every mode. Returns how many nudges went out."""
        now = now or utcnow()
        sent = 0
        async with self.hub.db.session() as s:
            modes = [(w.id, profiles_svc.autonomy_of(w)) for w in await s.scalars(select(Workspace))]
        for ws, level in modes:
            if level == "ask" or ws in self.hub.paused_workspaces:
                continue
            async with self.hub.db.session() as s:
                sent += await self._mode(s, ws, level, now)
        return sent

    async def _mode(self, s: AsyncSession, ws: str, level: str, now: datetime) -> int:
        active = (await tasks_svc.list_tasks(s, ws, status="in_progress")).tasks
        if not active:
            return 0
        paces = await insights.paces(s, ws)
        quiet = insights.stalled(active, paces, now, level)
        if not quiet:
            return 0
        ids = [t.id for t, _, _ in quiet]
        rows = (
            await s.execute(
                select(TaskEvent.task_id, func.count(), func.max(TaskEvent.created_at))
                .where(TaskEvent.task_id.in_(ids), TaskEvent.type == "nudge")
                .group_by(TaskEvent.task_id)
            )
        ).all()
        history = {tid: (n, last) for tid, n, last in rows}
        owner = answers_svc.owner_in(ws)
        sent = 0
        for t, reason, _hours in quiet:
            n, last = history.get(t.id, (0, None))
            if n >= MAX_NUDGES[level]:
                continue
            limit, _ = insights.quiet_limit(paces.get(t.owner or ""), level)
            if last is not None and (now - last).total_seconds() / 3600 < limit:
                continue  # give the last nudge as long as the agent usually needs
            task = await s.get(Task, t.id)
            if task is None or task.status != "in_progress" or not task.owner_id:
                continue
            await threads_svc.post_message(
                s,
                owner,
                f"@{task.owner_id} quick check-in on “{task.title}”: {reason} "
                "Post where it's at, or hand it back if you're stuck.",
                thread_id=task.thread_id,
                mentions=[task.owner_id],
                kind="system",
                task_id=task.id,
            )
            s.add(
                TaskEvent(
                    workspace_id=ws,
                    task_id=task.id,
                    actor_id=owner.id,
                    type="nudge",
                    to_value=task.owner_id,
                    note=reason[:500],
                )
            )
            sent += 1
        return sent
