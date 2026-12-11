"""The outbox: agents' posts to Slack or Teams waiting for the owner, when a connection asks for approval.

Nothing an agent writes reaches people outside Backbone until the owner sends it (as is, or edited) from
Needs you or from the Slack DM. Discarded posts stay listed with their status, so it's clear what went out.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Integration, OutboxItem, Thread, utcnow
from backbone.services.errors import Conflict, NotFound
from backbone.services.events import Event, emit

STATUSES = ("pending", "sending", "sent", "discarded", "failed")


def _changed(session: AsyncSession, item: OutboxItem) -> None:
    emit(session, Event("outbox.updated", item.workspace_id, {"id": item.id, "status": item.status}))


async def hold(
    session: AsyncSession, i: Integration, *, thread_id: int, message_id: int, author: str, target: str, text: str
) -> OutboxItem:
    item = OutboxItem(
        workspace_id=i.workspace_id,
        integration_id=i.id,
        thread_id=thread_id,
        message_id=message_id,
        author_id=author,
        target=target[:200],
        text=text,
    )
    session.add(item)
    await session.flush()
    _changed(session, item)
    return item


async def get(session: AsyncSession, ws: str, item_id: int) -> OutboxItem:
    item = await session.get(OutboxItem, item_id)
    if item is None or item.workspace_id != ws:
        raise NotFound(f"No outgoing post {item_id}.")
    return item


def claim(item: OutboxItem) -> None:
    """Mark a post as on its way. A failed one can be tried again."""
    if item.status not in ("pending", "failed"):
        raise Conflict(f"That post was already {item.status}.")
    item.status = "sending"


async def discard(session: AsyncSession, item: OutboxItem) -> None:
    if item.status not in ("pending", "failed"):
        raise Conflict(f"That post was already {item.status}.")
    item.status = "discarded"
    item.decided_at = utcnow()
    _changed(session, item)


async def settle(session: AsyncSession, item: OutboxItem, ok: bool, detail: str = "", text: str | None = None) -> None:
    if text is not None:
        item.text = text
    item.status = "sent" if ok else "failed"
    item.detail = detail[:500]
    item.decided_at = utcnow()
    _changed(session, item)


async def list_items(
    session: AsyncSession, ws: str, status: str | None = "pending", limit: int = 50
) -> list[dict[str, Any]]:
    q = (
        select(OutboxItem, Integration.name, Integration.kind, Thread.title)
        .join(Integration, Integration.id == OutboxItem.integration_id)
        .join(Thread, Thread.id == OutboxItem.thread_id)
        .where(OutboxItem.workspace_id == ws)
        .order_by(OutboxItem.id.desc())
        .limit(limit)
    )
    if status == "open":  # what still needs a decision
        q = q.where(OutboxItem.status.in_(("pending", "sending", "failed")))
    elif status:
        q = q.where(OutboxItem.status == status)
    return [
        {
            "id": item.id,
            "integration": item.integration_id,
            "integration_name": name,
            "kind": kind,
            "thread_id": item.thread_id,
            "thread_title": title,
            "message_id": item.message_id,
            "author": item.author_id,
            "target": item.target,
            "text": item.text,
            "status": item.status,
            "detail": item.detail,
            "created_at": item.created_at,
            "decided_at": item.decided_at,
        }
        for item, name, kind, title in (await session.execute(q)).all()
    ]
