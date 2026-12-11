"""Storage for OAuth sign-in: registered apps, one-time codes, and connections (grants).

A connection is one app acting as one agent. It holds the current access and refresh token,
both hashed; refreshing swaps both in one compare-and-set, so a replayed refresh token fails.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, OAuthClient, OAuthCode, OAuthGrant, utcnow
from backbone.schemas import Actor, ConnectionOut
from backbone.services.agents import actor_of, hash_token
from backbone.services.agents import paused_reason as agents_paused_reason
from backbone.services.errors import NotFound
from backbone.services.events import Event, emit

ACCESS_PREFIX = "bbo_"
REFRESH_PREFIX = "bbr_"
CODE_TTL = timedelta(minutes=10)
# Registrations that never complete a sign-in are cleared after this long.
UNUSED_CLIENT_TTL = timedelta(days=1)
USED_THROTTLE = timedelta(minutes=5)


def _secret(prefix: str = "") -> str:
    return prefix + secrets.token_urlsafe(32)


@dataclass
class IssuedTokens:
    access_token: str
    refresh_token: str
    expires_in: int
    scopes: list[str]


# ---- clients -------------------------------------------------------------------------------------


async def get_client(session: AsyncSession, client_id: str) -> OAuthClient | None:
    if not client_id or len(client_id) > 64:
        return None
    return await session.get(OAuthClient, client_id)


async def save_client(session: AsyncSession, client_id: str, name: str, info: dict[str, Any]) -> None:
    now = utcnow()
    await session.execute(
        delete(OAuthClient).where(OAuthClient.last_used_at.is_(None), OAuthClient.created_at < now - UNUSED_CLIENT_TTL)
    )
    session.add(OAuthClient(id=client_id, name=name[:200], info=info, created_at=now))


# ---- codes ---------------------------------------------------------------------------------------


async def create_code(session: AsyncSession, *, client_id: str, ws: str, agent_id: str, data: dict[str, Any]) -> str:
    now = utcnow()
    await session.execute(delete(OAuthCode).where(OAuthCode.expires_at < now))
    code = _secret()
    session.add(
        OAuthCode(
            code_hash=hash_token(code),
            client_id=client_id,
            workspace_id=ws,
            agent_id=agent_id,
            data=data,
            expires_at=now + CODE_TTL,
        )
    )
    return code


async def get_code(session: AsyncSession, code: str) -> OAuthCode | None:
    if not code or len(code) > 128:
        return None
    return await session.get(OAuthCode, hash_token(code))


async def consume_code(session: AsyncSession, code_hash: str) -> bool:
    """Delete the code; True only for the one caller that actually removed it."""
    result = await session.execute(delete(OAuthCode).where(OAuthCode.code_hash == code_hash))
    return result.rowcount == 1  # type: ignore[attr-defined]


# ---- grants --------------------------------------------------------------------------------------


async def agent_exists(session: AsyncSession, ws: str, agent_id: str) -> bool:
    return await session.get(Agent, (ws, agent_id)) is not None


async def create_grant(
    session: AsyncSession,
    *,
    client: OAuthClient,
    ws: str,
    agent_id: str,
    scopes: list[str],
    resource: str | None,
    access_ttl: timedelta,
    refresh_ttl: timedelta,
) -> IssuedTokens:
    now = utcnow()
    await session.execute(delete(OAuthGrant).where(OAuthGrant.refresh_expires_at < now))
    access, refresh = _secret(ACCESS_PREFIX), _secret(REFRESH_PREFIX)
    session.add(
        OAuthGrant(
            workspace_id=ws,
            agent_id=agent_id,
            client_id=client.id,
            client_name=client.name,
            scopes=scopes,
            resource=resource,
            access_hash=hash_token(access),
            access_expires_at=now + access_ttl,
            refresh_hash=hash_token(refresh),
            refresh_expires_at=now + refresh_ttl,
            created_at=now,
            last_used_at=now,
        )
    )
    client.last_used_at = now
    emit(session, Event("agent.updated", ws, {"agent_id": agent_id}))
    return IssuedTokens(access, refresh, int(access_ttl.total_seconds()), scopes)


async def grant_by_refresh(session: AsyncSession, token: str) -> OAuthGrant | None:
    if not token.startswith(REFRESH_PREFIX):
        return None
    q = select(OAuthGrant).where(OAuthGrant.refresh_hash == hash_token(token))
    return (await session.execute(q)).scalar_one_or_none()


async def grant_by_access(session: AsyncSession, token: str) -> OAuthGrant | None:
    if not token.startswith(ACCESS_PREFIX):
        return None
    q = select(OAuthGrant).where(OAuthGrant.access_hash == hash_token(token))
    return (await session.execute(q)).scalar_one_or_none()


async def rotate_grant(
    session: AsyncSession, grant_id: int, old_refresh_hash: str, *, access_ttl: timedelta, refresh_ttl: timedelta
) -> IssuedTokens | None:
    """Swap in fresh tokens. None if another refresh got there first (or the grant is gone)."""
    now = utcnow()
    access, refresh = _secret(ACCESS_PREFIX), _secret(REFRESH_PREFIX)
    result = await session.execute(
        update(OAuthGrant)
        .where(OAuthGrant.id == grant_id, OAuthGrant.refresh_hash == old_refresh_hash)
        .values(
            access_hash=hash_token(access),
            access_expires_at=now + access_ttl,
            refresh_hash=hash_token(refresh),
            refresh_expires_at=now + refresh_ttl,
            last_used_at=now,
        )
    )
    if result.rowcount != 1:  # type: ignore[attr-defined]
        return None
    grant = await session.get(OAuthGrant, grant_id)
    return IssuedTokens(access, refresh, int(access_ttl.total_seconds()), list(grant.scopes) if grant else [])


async def actor_for_access_token(
    session: AsyncSession, token: str, now: datetime | None = None
) -> tuple[Actor, str | None] | None:
    """The agent an access token acts as, and why it's paused (None if it isn't)."""
    now = now or utcnow()
    grant = await grant_by_access(session, token)
    if grant is None or grant.access_expires_at <= now:
        return None
    agent = await session.get(Agent, (grant.workspace_id, grant.agent_id))
    if agent is None:
        return None
    if grant.paused_at is not None:
        name = grant.client_name or "this app"
        return actor_of(agent), f"The owner paused {name}'s link. Nothing is lost; ask them to resume it."
    reason = agents_paused_reason(agent)
    if reason is None and (grant.last_used_at is None or now - grant.last_used_at > USED_THROTTLE):
        grant.last_used_at = now
    return actor_of(agent), reason


async def list_connections(session: AsyncSession, ws: str) -> list[ConnectionOut]:
    q = select(OAuthGrant).where(OAuthGrant.workspace_id == ws).order_by(OAuthGrant.agent_id, OAuthGrant.created_at)
    return [
        ConnectionOut(
            id=g.id,
            agent=g.agent_id,
            app=g.client_name or "An app",
            created_at=g.created_at,
            last_used_at=g.last_used_at,
            paused=g.paused_at is not None,
        )
        for g in (await session.execute(q)).scalars()
    ]


async def set_paused(session: AsyncSession, grant_id: int, ws: str, paused: bool) -> None:
    grant = await session.get(OAuthGrant, grant_id)
    if grant is None or grant.workspace_id != ws:
        raise NotFound(f"No connection {grant_id}.")
    grant.paused_at = (grant.paused_at or utcnow()) if paused else None
    emit(session, Event("agent.updated", grant.workspace_id, {"agent_id": grant.agent_id}))


async def revoke(session: AsyncSession, grant_id: int, ws: str | None = None) -> None:
    grant = await session.get(OAuthGrant, grant_id)
    if grant is None or (ws is not None and grant.workspace_id != ws):
        raise NotFound(f"No connection {grant_id}.")
    await session.delete(grant)
    emit(session, Event("agent.updated", grant.workspace_id, {"agent_id": grant.agent_id}))
