"""Integrations: signed webhooks that post another system's events into threads in one mode.

Each integration posts as its own crew member (kind "integration", no token). Events about the same
subject (a pull request, a work item, a job) stack in one thread, so agents read one conversation per
thing instead of a firehose. The signing secret is derived from the server key and a per-integration
salt; it is never stored, and rotating the salt issues a new one.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, Integration, IntegrationThread, utcnow
from backbone.schemas import OWNER_ID, IntegrationOut
from backbone.services import agents as agents_svc
from backbone.services import threads as threads_svc
from backbone.services.errors import Invalid, NotFound
from backbone.services.events import Event, emit

KINDS = {
    "github": ("GitHub", "github", "Posts GitHub events: issues, pull requests, reviews, CI runs, pushes, releases."),
    "azure_devops": ("Azure DevOps", "azure-devops", "Posts Azure DevOps events: pull requests, work items, builds."),
    "databricks": ("Databricks", "databricks", "Posts Databricks job and alert notifications."),
    "snowflake": ("Snowflake", "snowflake", "Posts messages sent from Snowflake procedures and tasks."),
    "generic": ("Webhook", "webhook", "Posts whatever is sent to its webhook."),
}
MAX_INTEGRATIONS = 50


@dataclass
class Incoming:
    """One event, already turned into words."""

    subject: str  # what it's about; events with the same subject share a thread
    title: str  # the thread title, used when the thread is new
    body: str  # markdown
    summary: str  # a few words for the integrations list ("pull_request opened")
    urgent: bool = False  # failures and change requests @mention the notify list even mid-thread
    delivery_id: str | None = None  # the sender's own id for this delivery, to drop retries


def secret_for(server_key: str, integration: Integration) -> str:
    raw = hmac.new(server_key.encode(), f"hook:{integration.id}:{integration.salt}".encode(), hashlib.sha256)
    return "bbh_" + raw.hexdigest()[:40]


def integration_out(i: Integration, *, base: str, server_key: str) -> IntegrationOut:
    return IntegrationOut(
        id=i.id,
        kind=i.kind,
        name=i.name,
        agent=i.agent_id,
        url=f"{base}/hooks/{i.id}",
        secret=secret_for(server_key, i),
        notify=list(i.notify or []),
        paused=i.paused_at is not None,
        created_at=i.created_at,
        last_event_at=i.last_event_at,
        last_event=i.last_event,
        event_count=i.event_count,
    )


async def _check_notify(session: AsyncSession, ws: str, notify: Sequence[str]) -> list[str]:
    known = await agents_svc.active_ids(session, ws) | {OWNER_ID}
    ids = sorted({agents_svc.normalize_id(n) for n in notify if n and n.strip()})
    unknown = [n for n in ids if n not in known]
    if unknown:
        raise Invalid(f"No crew member(s) {', '.join(unknown)} in this mode.")
    return ids


async def _free_agent_id(session: AsyncSession, ws: str, base: str) -> str:
    for n in range(1, 100):
        candidate = base if n == 1 else f"{base}-{n}"
        if await session.get(Agent, (ws, candidate)) is None:
            return candidate
    raise Invalid("Too many integrations of that kind.")


async def create(session: AsyncSession, ws: str, kind: str, name: str | None, notify: Sequence[str]) -> Integration:
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {sorted(KINDS)}.")
    count = len((await session.execute(select(Integration.id).where(Integration.workspace_id == ws))).all())
    if count >= MAX_INTEGRATIONS:
        raise Invalid(f"That's {MAX_INTEGRATIONS} integrations already.")
    label, base_id, description = KINDS[kind]
    name = " ".join((name or label).split())[:128] or label
    agent_id = await _free_agent_id(session, ws, base_id)
    await agents_svc.create_agent(session, ws, agent_id, name, "integration", description, issue_token=False)
    integration = Integration(
        id=secrets.token_urlsafe(18),
        workspace_id=ws,
        agent_id=agent_id,
        kind=kind,
        name=name,
        notify=await _check_notify(session, ws, notify),
        salt=secrets.token_hex(8),
    )
    session.add(integration)
    await session.flush()
    return integration


async def get(session: AsyncSession, ws: str, integration_id: str) -> Integration:
    i = await session.get(Integration, integration_id)
    if i is None or i.workspace_id != ws:
        raise NotFound(f"No integration '{integration_id}'.")
    return i


async def list_all(session: AsyncSession, ws: str) -> list[Integration]:
    q = select(Integration).where(Integration.workspace_id == ws).order_by(Integration.created_at)
    return list((await session.execute(q)).scalars())


async def update(
    session: AsyncSession,
    ws: str,
    integration_id: str,
    *,
    name: str | None = None,
    notify: Sequence[str] | None = None,
    paused: bool | None = None,
    new_secret: bool = False,
) -> Integration:
    i = await get(session, ws, integration_id)
    if name is not None:
        i.name = " ".join(name.split())[:128] or i.name
        agent = await agents_svc.get_agent(session, ws, i.agent_id)
        agent.name = i.name
    if notify is not None:
        i.notify = await _check_notify(session, ws, notify)
    if paused is not None:
        i.paused_at = (i.paused_at or utcnow()) if paused else None
    if new_secret:
        i.salt = secrets.token_hex(8)
    await session.flush()
    return i


async def delete(session: AsyncSession, ws: str, integration_id: str) -> None:
    """Stop the webhook. Its crew member stays (paused), so the threads it posted keep their author."""
    i = await get(session, ws, integration_id)
    agent = await session.get(Agent, (ws, i.agent_id))
    if agent is not None:
        agent.is_active = False
        emit(session, Event("agent.updated", ws, {"agent_id": agent.id}))
    await session.delete(i)


async def deliver(session: AsyncSession, integration: Integration, event: Incoming) -> int:
    """Post the event in its subject's thread (starting one if needed); returns the thread id."""
    actor = agents_svc.actor_of(await agents_svc.get_agent(session, integration.workspace_id, integration.agent_id))
    link = await session.get(IntegrationThread, (integration.id, event.subject[:200]))
    if link is not None:
        try:
            await threads_svc.get_thread(session, integration.workspace_id, link.thread_id)
        except NotFound:
            await session.delete(link)
            link = None
    mentions = list(integration.notify or []) if (link is None or event.urgent) else []
    result = await threads_svc.post_message(
        session,
        actor,
        event.body,
        thread_id=link.thread_id if link else None,
        title=None if link else event.title,
        mentions=mentions,
        idempotency_key=f"{integration.id}:{event.delivery_id}" if event.delivery_id else None,
    )
    if result.duplicate:  # the sender retried a delivery we already posted
        return result.thread_id
    if link is None:
        session.add(
            IntegrationThread(integration_id=integration.id, subject=event.subject[:200], thread_id=result.thread_id)
        )
    integration.last_event_at = utcnow()
    integration.last_event = event.summary[:200]
    integration.event_count = (integration.event_count or 0) + 1
    return result.thread_id


async def touch(session: AsyncSession, integration: Integration, summary: str) -> None:
    """Record a delivery that posts nothing (a ping, an event we skip), so the owner sees it's wired up."""
    integration.last_event_at = utcnow()
    integration.last_event = summary[:200]
