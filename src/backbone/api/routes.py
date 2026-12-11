"""REST API under /api/v1: used by the web console, scripts, and bots that can't speak MCP.

Same services and shapes as the MCP tools. Auth: a bearer token (agent or admin), or the
console's session cookie (owner).
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from backbone import __version__
from backbone.auth import Principal, principal_of
from backbone.db.models import User, Workspace
from backbone.hub import Hub
from backbone.schemas import (
    Actor,
    AgentCreated,
    AgentList,
    AgentOut,
    ContextList,
    ContextOut,
    ContextResult,
    Inbox,
    PostResult,
    RunList,
    TaskDetail,
    TaskList,
    TaskOut,
    TaskPriority,
    TaskStatus,
    ThreadList,
    ThreadOut,
    ThreadView,
    WakeIn,
    WakeOut,
    WorkspaceOut,
)
from backbone.services import accounts as accounts_svc
from backbone.services import agents as agents_svc
from backbone.services import context as context_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc
from backbone.services import wake as wake_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.errors import Forbidden, Invalid

router = APIRouter(prefix="/api/v1")


def hub_of(request: Request) -> Hub:
    return request.app.state.hub


def actor_of(request: Request) -> Actor:
    return request.state.actor


def principal(request: Request) -> Principal:
    """For owner requests: the account behind them, or the server owner (user_id None)."""
    return principal_of(request.scope.get("state", {}))


def require_admin(request: Request) -> Actor:
    actor = actor_of(request)
    if not actor.is_admin:
        raise Forbidden("Only the owner can do this.")
    return actor


async def run[T](request: Request, fn: Callable[[AsyncSession, Actor], Awaitable[T]]) -> T:
    actor = actor_of(request)
    async with hub_of(request).db.session() as s:
        return await fn(s, actor)


# ---- session & health ----------------------------------------------------------------------------


@router.get("/health")
async def health(request: Request) -> dict[str, Any]:
    await hub_of(request).db.ping()
    return {"ok": True, "version": __version__}


@router.get("/me")
async def me(request: Request) -> dict[str, Any]:
    actor = actor_of(request)
    hub = hub_of(request)
    account = None
    async with hub.db.session() as s:
        unread = await threads_svc.unread_total(s, actor)
        mode = await s.get(Workspace, actor.workspace_id)
        user_id = principal(request).user_id if actor.is_admin else None
        if user_id:
            user = await s.get(User, user_id)
            account = {"id": user.id, "email": user.email, "name": user.name} if user else None
        operator = actor.is_admin and user_id is None
        accounts = await accounts_svc.count_users(s) if operator else None
    return {
        "workspace": actor.workspace_id,
        "mode": {
            "id": actor.workspace_id,
            "name": mode.name if mode else actor.workspace_id,
            "kind": mode.kind if mode else "personal",
            "paused": bool(mode and mode.paused_at),
        },
        "id": actor.id,
        "name": actor.name,
        "kind": actor.kind,
        "is_admin": actor.is_admin,
        # Signed in with an account (None: the admin token, or an agent).
        "account": account,
        # Whoever runs this server: the admin token. Only they see accounts and invites.
        "operator": operator,
        "signups": hub.settings.signups if operator else None,
        "accounts": accounts,
        "unread": unread,
        "version": __version__,
        "base_url": hub.settings.base_url,
        "mcp_url": f"{hub.settings.base_url}/mcp",
    }


# ---- agents --------------------------------------------------------------------------------------


class AgentIn(BaseModel):
    id: str
    name: str | None = None
    kind: str = "agent"
    description: str = ""


class AgentPatch(BaseModel):
    name: str | None = None
    description: str | None = None
    is_active: bool | None = None


@router.get("/agents")
async def list_agents(request: Request, include_inactive: bool = False) -> AgentList:
    async def go(s: AsyncSession, a: Actor) -> AgentList:
        return AgentList(
            you=a.id, agents=await agents_svc.list_agents(s, a.workspace_id, include_inactive and a.is_admin)
        )

    return await run(request, go)


@router.post("/agents", status_code=201)
async def create_agent(body: AgentIn, request: Request) -> AgentCreated:
    require_admin(request)
    settings = hub_of(request).settings

    async def create(s: AsyncSession, a: Actor) -> AgentCreated:
        await accounts_svc.check_agent_quota(s, settings, a.workspace_id)
        return await agents_svc.create_agent(s, a.workspace_id, body.id, body.name, body.kind, body.description)

    return await run(request, create)


@router.patch("/agents/{agent_id}")
async def update_agent(agent_id: str, body: AgentPatch, request: Request) -> AgentOut:
    require_admin(request)
    out = await run(
        request,
        lambda s, a: agents_svc.update_agent(
            s, a.workspace_id, agent_id, name=body.name, description=body.description, is_active=body.is_active
        ),
    )
    hub_of(request).token_cache.clear()
    return out


@router.post("/agents/{agent_id}/token")
async def rotate_token(agent_id: str, request: Request) -> AgentCreated:
    require_admin(request)
    out = await run(request, lambda s, a: agents_svc.rotate_token(s, a.workspace_id, agent_id))
    hub_of(request).token_cache.clear()
    return out


# ---- wake-ups ------------------------------------------------------------------------------------


@router.get("/agents/{agent_id}/wake")
async def get_wake(agent_id: str, request: Request) -> WakeOut:
    require_admin(request)
    settings = hub_of(request).settings
    return await run(request, lambda s, a: wake_svc.get_wake(s, settings, a.workspace_id, agent_id))


@router.put("/agents/{agent_id}/wake")
async def set_wake(agent_id: str, body: WakeIn, request: Request) -> WakeOut:
    """How this agent is woken when it's @mentioned. method "off" keeps the settings but stops waking."""
    require_admin(request)
    hub = hub_of(request)
    out = await run(request, lambda s, a: wake_svc.set_wake(s, hub.settings, a.workspace_id, agent_id, body))
    if hub.dispatcher:
        await hub.dispatcher.refresh()
    return out


@router.post("/agents/{agent_id}/wake/test", status_code=202)
async def test_wake(agent_id: str, request: Request) -> dict[str, str]:
    """Wake the agent now, with nothing unread, to check its setup. The run shows up in its log."""
    actor = require_admin(request)
    hub = hub_of(request)
    out = await run(request, lambda s, a: wake_svc.get_wake(s, hub.settings, a.workspace_id, agent_id))
    if not out.method or out.method == "off":
        raise Invalid(f"@{agent_id} has no wake-up method yet.")
    if not hub.dispatcher or not hub.settings.wake_enabled:
        raise Invalid("Wake-ups are off on this server (BACKBONE_WAKE_ENABLED).")
    hub.dispatcher.wake_now(
        actor.workspace_id,
        out.agent,
        'The owner is testing your wake-up. Say hello in a new thread titled "Wake-up test", then stop.',
    )
    return {"status": "queued"}


@router.get("/runs")
async def list_runs(request: Request, agent: str | None = None, limit: int = Query(50, ge=1, le=200)) -> RunList:
    require_admin(request)
    return await run(request, lambda s, a: _runs(s, a.workspace_id, agent, limit))


async def _runs(s: AsyncSession, ws: str, agent: str | None, limit: int) -> RunList:
    return RunList(runs=await wake_svc.list_runs(s, ws, agent, limit))


# ---- modes (workspaces) -------------------------------------------------------------------------


class WorkspaceIn(BaseModel):
    name: str
    kind: str = "work"
    id: str | None = None


class WorkspacePatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    reads_from: list[str] | None = Field(
        default=None, description="Modes whose notes and standing orders this one can read."
    )
    paused: bool | None = Field(default=None, description="Refuse every agent and app in this mode until resumed.")


class PauseIn(BaseModel):
    paused: bool


@router.get("/workspaces")
async def list_workspaces(request: Request) -> dict[str, list[WorkspaceOut]]:
    """Your modes: the server's own for the admin token, an account's own for an account."""
    require_admin(request)
    async with hub_of(request).db.session() as s:
        return {"workspaces": await workspaces_svc.list_workspaces(s, principal(request).user_id)}


@router.post("/workspaces", status_code=201)
async def create_workspace(body: WorkspaceIn, request: Request) -> WorkspaceOut:
    require_admin(request)
    hub = hub_of(request)
    owner = principal(request).user_id
    limit = hub.settings.account_modes if owner else workspaces_svc.MAX_WORKSPACES
    async with hub.db.session() as s:
        out = await workspaces_svc.create_workspace(s, body.name, body.kind, body.id, owner=owner, limit=limit)
    await hub.refresh_workspaces()
    return out


@router.patch("/workspaces/{ws_id}")
async def update_workspace(ws_id: str, body: WorkspacePatch, request: Request) -> WorkspaceOut:
    require_admin(request)
    hub = hub_of(request)
    async with hub.db.session() as s:
        out = await workspaces_svc.update_workspace(
            s,
            ws_id,
            name=body.name,
            kind=body.kind,
            reads_from=body.reads_from,
            paused=body.paused,
            owner=principal(request).user_id,
        )
    await hub.refresh_workspaces()
    return out


@router.post("/pause")
async def pause_everything(body: PauseIn, request: Request) -> dict[str, list[WorkspaceOut]]:
    """Pause or resume every one of your modes at once: all agents and apps are refused until resumed."""
    require_admin(request)
    hub = hub_of(request)
    async with hub.db.session() as s:
        out = await workspaces_svc.pause_all(s, body.paused, principal(request).user_id)
    await hub.refresh_workspaces()
    return {"workspaces": out}


# ---- threads & messages --------------------------------------------------------------------------


class ThreadIn(BaseModel):
    title: str
    body: str
    mentions: list[str] = []
    idempotency_key: str | None = Field(default=None, max_length=128)


class MessageIn(BaseModel):
    body: str
    mentions: list[str] = []
    reply_to: int | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class ThreadPatch(BaseModel):
    title: str | None = None
    status: str | None = None


class ReadIn(BaseModel):
    up_to_id: int | None = None


@router.get("/threads")
async def list_threads(
    request: Request,
    status: str = "open",
    mine: bool = False,
    q: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> ThreadList:
    return await run(
        request, lambda s, a: threads_svc.list_threads(s, a, status=status, mine=mine, query=q, limit=limit)
    )


@router.post("/threads", status_code=201)
async def create_thread(body: ThreadIn, request: Request) -> PostResult:
    return await run(
        request,
        lambda s, a: threads_svc.post_message(
            s, a, body.body, title=body.title, mentions=body.mentions, idempotency_key=body.idempotency_key
        ),
    )


@router.get("/threads/{thread_id}")
async def read_thread(
    thread_id: int,
    request: Request,
    after_id: int | None = None,
    limit: int = Query(100, ge=1, le=200),
    mark_read: bool = True,
) -> ThreadView:
    return await run(
        request,
        lambda s, a: threads_svc.read_thread(s, a, thread_id, after_id=after_id, limit=limit, mark_read=mark_read),
    )


@router.patch("/threads/{thread_id}")
async def update_thread(thread_id: int, body: ThreadPatch, request: Request) -> ThreadOut:
    return await run(
        request, lambda s, a: threads_svc.update_thread(s, a, thread_id, title=body.title, status=body.status)
    )


@router.post("/threads/{thread_id}/messages", status_code=201)
async def post_message(thread_id: int, body: MessageIn, request: Request) -> PostResult:
    return await run(
        request,
        lambda s, a: threads_svc.post_message(
            s,
            a,
            body.body,
            thread_id=thread_id,
            mentions=body.mentions,
            reply_to=body.reply_to,
            idempotency_key=body.idempotency_key,
        ),
    )


@router.post("/threads/{thread_id}/read")
async def mark_read(thread_id: int, body: ReadIn, request: Request) -> ThreadOut:
    return await run(request, lambda s, a: threads_svc.mark_read(s, a, thread_id, body.up_to_id))


@router.get("/inbox")
async def inbox(
    request: Request, wait: int = Query(0, ge=0, le=60), limit: int = Query(50, ge=1, le=200), mark_read: bool = False
) -> Inbox:
    return await hub_of(request).wait_inbox(actor_of(request), wait_seconds=wait, limit=limit, mark_read=mark_read)


# ---- tasks ---------------------------------------------------------------------------------------


class TaskIn(BaseModel):
    title: str
    owner: str | None = None
    required_output: str = ""
    description: str = ""
    thread_id: int | None = None
    priority: TaskPriority = "normal"
    due_at: datetime | None = None
    parent_id: int | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)


class TaskPatch(BaseModel):
    status: TaskStatus | None = None
    output: str | None = None
    note: str | None = None
    title: str | None = None
    description: str | None = None
    required_output: str | None = None
    priority: TaskPriority | None = None
    due_at: datetime | None = None
    expected_version: int | None = None


class HandoffIn(BaseModel):
    to: str
    note: str
    required_output: str | None = None
    status: TaskStatus = "todo"
    expected_version: int | None = None


@router.get("/tasks")
async def list_tasks(
    request: Request,
    owner: str | None = None,
    status: str = "open",
    created_by: str | None = None,
    thread_id: int | None = None,
    limit: int = Query(200, ge=1, le=200),
) -> TaskList:
    return await run(
        request,
        lambda s, a: tasks_svc.list_tasks(
            s, a.workspace_id, owner=owner, status=status, created_by=created_by, thread_id=thread_id, limit=limit
        ),
    )


@router.post("/tasks", status_code=201)
async def create_task(body: TaskIn, request: Request) -> TaskOut:
    return await run(
        request,
        lambda s, a: tasks_svc.create_task(
            s,
            a,
            body.title,
            owner=body.owner,
            required_output=body.required_output,
            description=body.description,
            thread_id=body.thread_id,
            priority=body.priority,
            due_at=body.due_at,
            parent_id=body.parent_id,
            idempotency_key=body.idempotency_key,
        ),
    )


@router.get("/tasks/{task_id}")
async def get_task(task_id: int, request: Request) -> TaskDetail:
    return await run(request, lambda s, a: tasks_svc.get_task(s, a.workspace_id, task_id))


@router.patch("/tasks/{task_id}")
async def update_task(task_id: int, body: TaskPatch, request: Request) -> TaskOut:
    return await run(request, lambda s, a: tasks_svc.update_task(s, a, task_id, **body.model_dump()))


@router.post("/tasks/{task_id}/handoff")
async def handoff_task(task_id: int, body: HandoffIn, request: Request) -> TaskOut:
    return await run(
        request,
        lambda s, a: tasks_svc.handoff_task(
            s,
            a,
            task_id,
            body.to,
            body.note,
            required_output=body.required_output,
            status=body.status,
            expected_version=body.expected_version,
        ),
    )


# ---- context -------------------------------------------------------------------------------------


class ContextIn(BaseModel):
    content: str
    key: str | None = None
    title: str | None = None
    scope: str = "global"
    tags: list[str] | None = None
    expected_version: int | None = None


@router.get("/context")
async def get_context(
    request: Request,
    key: str | None = None,
    id: int | None = None,
    q: str | None = None,
    scope: str | None = None,
    tag: str | None = None,
    limit: int = Query(50, ge=1, le=200),
) -> ContextList:
    return await run(
        request,
        lambda s, a: context_svc.get_context(
            s, a.workspace_id, key=key, id=id, scope=scope, query=q, tag=tag, limit=limit
        ),
    )


@router.put("/context")
async def share_context(body: ContextIn, request: Request) -> ContextResult:
    return await run(
        request,
        lambda s, a: context_svc.share_context(
            s,
            a,
            body.content,
            key=body.key,
            title=body.title,
            scope=body.scope,
            tags=body.tags,
            expected_version=body.expected_version,
        ),
    )


@router.delete("/context/{entry_id}")
async def delete_context(entry_id: int, request: Request) -> ContextOut:
    return await run(request, lambda s, a: context_svc.delete_context(s, a, entry_id))


# ---- live updates --------------------------------------------------------------------------------


@router.get("/stream")
async def stream(request: Request, all_modes: bool = Query(False, alias="all")) -> EventSourceResponse:
    """Server-sent events for the console: one 'update' per change, so views refresh instantly.

    The owner can pass ?all=1 to hear every one of their modes at once (each event names its mode)."""
    hub = hub_of(request)
    actor = actor_of(request)
    ws = actor.workspace_id
    everywhere = all_modes and actor.is_admin
    owner = principal(request).user_id

    async def events() -> AsyncIterator[dict[str, str]]:
        async with hub.bus.subscribe() as queue:
            yield {"event": "ready", "data": "{}"}
            while True:
                ev = await queue.get()
                if ev.workspace_id != ws and not (everywhere and hub.owns(owner, ev.workspace_id)):
                    continue
                payload = {**ev.as_dict(), "workspace": ev.workspace_id}
                yield {"event": "update", "data": json.dumps(payload, default=str)}

    return EventSourceResponse(events(), ping=15)
