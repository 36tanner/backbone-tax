"""Workspaces and agents: registration, tokens, authentication, presence, status."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, Task, Workspace, utcnow
from backbone.schemas import OPEN_STATUSES, OWNER_ID, Actor, AgentCreated, AgentOut
from backbone.services.errors import Conflict, Invalid, NotFound
from backbone.services.events import Event, emit

AGENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
WORKSPACE_ID_RE = AGENT_ID_RE
RESERVED_IDS = {"all", "everyone", "admin", "system", "me", "you", OWNER_ID}
KINDS = {"agent", "human", "integration"}  # integration: posts webhook events, holds no token
SEEN_THROTTLE = timedelta(seconds=30)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_token() -> str:
    return "bb_" + secrets.token_urlsafe(32)


def tokens_equal(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def normalize_id(agent_id: str) -> str:
    return agent_id.strip().lstrip("@").lower()


def agent_out(a: Agent, open_tasks: int = 0) -> AgentOut:
    return AgentOut(
        id=a.id,
        name=a.name,
        kind=a.kind,
        description=a.description,
        is_active=a.is_active,
        status=a.status or "",
        status_at=a.status_at,
        created_at=a.created_at,
        last_seen_at=a.last_seen_at,
        open_tasks=open_tasks,
        wake="" if not a.wake or a.wake.get("method", "off") == "off" else a.wake["method"],
    )


def actor_of(a: Agent, is_admin: bool = False) -> Actor:
    return Actor(workspace_id=a.workspace_id, id=a.id, name=a.name, kind=a.kind, is_admin=is_admin)


async def ensure_workspace(session: AsyncSession, ws: str, name: str | None = None) -> Workspace:
    """Create the workspace and its human owner agent if they don't exist yet."""
    if not WORKSPACE_ID_RE.match(ws):
        raise Invalid("Workspace id must be 2-64 chars: lowercase letters, digits, '-' or '_'.")
    workspace = await session.get(Workspace, ws)
    if workspace is None:
        workspace = Workspace(id=ws, name=name or ws)
        session.add(workspace)
        await session.flush()
    if await session.get(Agent, (ws, OWNER_ID)) is None:
        session.add(
            Agent(
                workspace_id=ws,
                id=OWNER_ID,
                name="Owner",
                kind="human",
                description="The human who runs this workspace.",
            )
        )
        await session.flush()
    return workspace


async def create_agent(
    session: AsyncSession,
    ws: str,
    agent_id: str,
    name: str | None = None,
    kind: str = "agent",
    description: str = "",
    *,
    issue_token: bool = True,
) -> AgentCreated:
    """Register an agent. issue_token=False is for agents that will only sign in through OAuth."""
    agent_id = normalize_id(agent_id)
    if not AGENT_ID_RE.match(agent_id):
        raise Invalid("Agent id must be 2-64 chars: lowercase letters, digits, '-' or '_' (e.g. 'claude-code').")
    if agent_id in RESERVED_IDS:
        raise Invalid(f"'{agent_id}' is reserved.")
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {sorted(KINDS)}")
    if await session.get(Agent, (ws, agent_id)):
        raise Conflict(f"Agent '{agent_id}' already exists. Issue it a new token instead.")
    token = new_token() if issue_token else ""
    agent = Agent(
        workspace_id=ws,
        id=agent_id,
        name=(name or agent_id).strip()[:128],
        kind=kind,
        description=description.strip(),
        token_hash=hash_token(token) if token else None,
    )
    session.add(agent)
    await session.flush()
    emit(session, Event("agent.updated", ws, {"agent_id": agent_id}))
    return AgentCreated(agent=agent_out(agent), token=token)


async def get_agent(session: AsyncSession, ws: str, agent_id: str) -> Agent:
    agent = await session.get(Agent, (ws, normalize_id(agent_id)))
    if agent is None:
        raise NotFound(f"No agent '{agent_id}'. Call list_agents to see who is registered.")
    return agent


async def rotate_token(session: AsyncSession, ws: str, agent_id: str) -> AgentCreated:
    agent = await get_agent(session, ws, agent_id)
    if agent.id == OWNER_ID:
        raise Invalid("The owner signs in with the admin token; it has no agent token.")
    token = new_token()
    agent.token_hash = hash_token(token)
    agent.is_active = True
    emit(session, Event("agent.updated", ws, {"agent_id": agent.id}))
    return AgentCreated(agent=agent_out(agent), token=token)


async def update_agent(
    session: AsyncSession,
    ws: str,
    agent_id: str,
    *,
    name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
) -> AgentOut:
    agent = await get_agent(session, ws, agent_id)
    if name is not None:
        agent.name = name.strip()[:128] or agent.id
    if description is not None:
        agent.description = description.strip()[:2000]
    if is_active is not None:
        if agent.id == OWNER_ID and not is_active:
            raise Invalid("The owner can't be paused.")
        agent.is_active = is_active
    emit(session, Event("agent.updated", ws, {"agent_id": agent.id}))
    return agent_out(agent)


async def set_status(session: AsyncSession, actor: Actor, status: str, description: str | None = None) -> AgentOut:
    agent = await get_agent(session, actor.workspace_id, actor.id)
    agent.status = " ".join((status or "").split())[:200]
    agent.status_at = utcnow() if agent.status else None
    if description is not None:
        agent.description = description.strip()[:2000]
    emit(session, Event("agent.updated", actor.workspace_id, {"agent_id": agent.id}))
    return agent_out(agent)


async def authenticate(session: AsyncSession, token: str) -> Agent | None:
    """The agent a token belongs to, paused or not: the caller decides what a paused agent may do."""
    if not token.startswith("bb_"):
        return None
    return (await session.execute(select(Agent).where(Agent.token_hash == hash_token(token)))).scalar_one_or_none()


def paused_reason(agent: Agent) -> str | None:
    return None if agent.is_active else f"@{agent.id} is paused by the owner. Nothing is lost; ask them to resume it."


async def touch(session: AsyncSession, ws: str, agent_id: str, now: datetime | None = None) -> bool:
    """Record that an agent is active. Writes at most every SEEN_THROTTLE per agent."""
    now = now or utcnow()
    agent = await session.get(Agent, (ws, agent_id))
    if agent is None:
        return False
    if agent.last_seen_at and now - agent.last_seen_at < SEEN_THROTTLE:
        return False
    agent.last_seen_at = now
    emit(session, Event("agent.updated", ws, {"agent_id": agent_id}))
    return True


async def list_agents(session: AsyncSession, ws: str, include_inactive: bool = False) -> list[AgentOut]:
    q = select(Agent).where(Agent.workspace_id == ws).order_by(Agent.kind.desc(), Agent.id)
    if not include_inactive:
        q = q.where(Agent.is_active.is_(True))
    agents = (await session.execute(q)).scalars().all()
    counts = dict(
        (
            await session.execute(
                select(Task.owner_id, func.count())
                .where(Task.workspace_id == ws, Task.status.in_(OPEN_STATUSES))
                .group_by(Task.owner_id)
            )
        ).all()
    )
    return [agent_out(a, counts.get(a.id, 0)) for a in agents]


async def active_ids(session: AsyncSession, ws: str) -> set[str]:
    """Who can be @mentioned: active agents and the owner. Integrations only talk; they never read."""
    q = select(Agent.id).where(Agent.workspace_id == ws, Agent.is_active.is_(True), Agent.kind != "integration")
    return set((await session.execute(q)).scalars())
