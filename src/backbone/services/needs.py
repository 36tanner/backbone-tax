"""What needs you, worked out once on the server.

The console used to stitch this together from six requests, and the rail badge, the home page and the
other modes' counts each did it again. Now there's one answer: fewer round trips on a phone, and every
number on screen comes from the same query.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Workspace, utcnow
from backbone.schemas import OWNER_ID
from backbone.services import answers as answers_svc
from backbone.services import insights
from backbone.services import outbox as outbox_svc
from backbone.services import profiles as profiles_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc


async def needs(session: AsyncSession, ws: str) -> dict[str, Any]:
    owner = answers_svc.owner_in(ws)
    mode = await session.get(Workspace, ws)
    autonomy = profiles_svc.autonomy_of(mode)
    now = utcnow()

    mine = (await tasks_svc.list_tasks(session, ws, owner=OWNER_ID, status="open")).tasks
    inbox = await threads_svc.inbox(session, owner, limit=100, mark_read=False)
    blocked = (await tasks_svc.list_tasks(session, ws, status="blocked,failed")).tasks
    active = (await tasks_svc.list_tasks(session, ws, status="in_progress")).tasks
    answers = (await answers_svc.list_answers(session, ws, days=30)).answers
    held = await outbox_svc.list_items(session, ws, "open")
    paces = await insights.paces(session, ws)

    checked = {a.question_id: a for a in answers}
    settled = {qid for qid, a in checked.items() if a.status in ("answered", "kept")}
    review = [a for a in answers if a.status == "answered"]

    stuck: list[dict[str, Any]] = [{**t.model_dump(), "reason": None} for t in blocked if t.owner != OWNER_ID]
    for t, reason, quiet in insights.stalled(active, paces, now, autonomy):
        stuck.append({**t.model_dump(), "reason": reason, "quiet_hours": quiet})

    covered = {t.id for t in mine} | {t["id"] for t in stuck}
    mentioned = set(inbox.mentions_you)
    mentions: list[dict[str, Any]] = []
    other_unread: list[dict[str, Any]] = []
    for thread in inbox.threads:
        n_other = 0
        for m in thread.messages:
            # News about a task that needs nothing from you (an agent finished your task, or passed it on)
            # is worth reading, not answering, so it goes with the rest of the unread.
            fyi = m.kind in ("status", "handoff") and m.task_id not in covered
            if m.id not in mentioned or fyi:
                n_other += 1
                continue
            # A task's own announcements (handed to you, status changes) are already listed with the task.
            if m.id in settled or (m.kind != "message" and m.task_id in covered):
                continue
            mentions.append({**m.model_dump(), "title": thread.title})
        if n_other:
            other_unread.append({"thread_id": thread.thread_id, "title": thread.title, "n": n_other})

    def from_of(t: Any) -> str:
        return t.created_by if t.created_by != OWNER_ID else "?"

    items = [
        *(
            {"who": from_of(t), "what": "review" if t.status == "review" else "task", "target": f"t{t.id}"}
            for t in mine
        ),
        *({"who": m["author"], "what": "question", "target": f"m{m['id']}"} for m in mentions),
        *(
            {
                "who": t["owner"] or "?",
                "what": "stalled" if t["status"] == "in_progress" else t["status"],
                "target": f"s{t['id']}",
            }
            for t in stuck
        ),
        *({"who": o["author"], "what": "to send", "target": f"o{o['id']}"} for o in held),
    ]
    return {
        "count": len(items),
        "items": items,
        "mine": mine,
        "mentions": mentions,
        "stuck": stuck,
        "review": review,
        "checked": {str(k): v for k, v in checked.items()},
        "held": held,
        "other_unread": other_unread,
        "autonomy": autonomy,
        "profile": profiles_svc.settings_of(mode).get("profile") if mode else None,
    }


async def counts(session: AsyncSession, mode_ids: list[str]) -> dict[str, int]:
    return {ws: (await needs(session, ws))["count"] for ws in mode_ids}
