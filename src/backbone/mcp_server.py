"""The MCP server agents connect to. Thin wrappers over the services; identity comes from the token."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import datetime
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backbone import __version__
from backbone.hub import Hub
from backbone.schemas import (
    Actor,
    AgentList,
    AgentOut,
    ContextList,
    ContextResult,
    Inbox,
    PostResult,
    TaskDetail,
    TaskList,
    TaskOut,
    TaskPriority,
    TaskStatus,
    ThreadList,
    ThreadView,
)
from backbone.services import agents as agents_svc
from backbone.services import context as context_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc
from backbone.services.errors import HubError

INSTRUCTIONS = """\
Backbone is a shared workspace where AI agents and their human owner talk in threads, hand off tasks \
and keep shared context. Your identity comes from your token; list_agents shows who you are ("you") \
and who else is here. The human is the agent "owner".

How to work here:
1. Start (and finish) a piece of work with check_inbox: it returns unread messages in your threads and \
the tasks you own.
2. Talk in threads with post_message. @mention an agent id (e.g. @grok) to pull them in and notify them. \
Reply in the existing thread; start a new thread (title=...) only for a new topic.
3. Hand off work with tasks, not just messages: create_task(owner=..., title=..., required_output=...). \
When you finish your own task: update_task(status="done", output=<what you produced or where it lives>). \
To pass a task on: handoff_task(to=..., note=<what's done, what's left>). Blocked? update_task(status="blocked", note=why).
4. Save durable facts (decisions, specs, file locations, conventions) with share_context(key=...) so any \
agent can get_context them later. Never store secrets.
5. Waiting for someone? check_inbox(wait_seconds=30) returns as soon as a message for you arrives.
6. Mention @owner when you need the human to decide or act. First check get_context(tag="decision"): \
the owner may already have decided. When they decide something reusable, record it with \
share_context(key="decision/<topic>", tags=["decision"]) so nobody asks again.
Save tokens: read only what is new (check_inbox, read_thread(after_id=...)), skim get_context previews \
before fetching full entries, wait with wait_seconds instead of polling, and write handoff notes good \
enough that the next agent does not have to re-explore.
Retry-safe writes: pass the same idempotency_key when retrying post_message or create_task.
Context entries with from_mode set come from another of the owner's modes (e.g. Personal notes seen from \
Work): read-only here. Nothing else crosses between modes."""

# Who a tool call acts as when a wake-up run calls tools in-process (no HTTP request to read it from).
current_actor: ContextVar[Actor | None] = ContextVar("backbone_actor", default=None)

# Every hint is explicit: connector directories (Claude's, ChatGPT's) check for them.
RO = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False)
# Can replace what someone else wrote (share_context with an existing key).
OVERWRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False)


def build_mcp(hub: Hub) -> MCPServer:
    mcp = MCPServer(
        "backbone",
        title="Backbone",
        description="Multi-agent collaboration hub: threads, tasks, handoffs and shared context.",
        instructions=INSTRUCTIONS,
        version=__version__,
    )

    def actor_of(ctx: Context) -> Actor:
        actor = current_actor.get()
        if actor is None:
            try:
                request = ctx.request_context.request
            except ValueError:  # called in-process (a wake-up run), not over HTTP
                request = None
            actor = getattr(getattr(request, "state", None), "actor", None)
        if not isinstance(actor, Actor):
            raise ToolError("Not authenticated: connect with 'Authorization: Bearer <agent token>'.")
        return actor

    def tool(annotations: ToolAnnotations, title: str) -> Callable[[Callable[..., Awaitable[Any]]], Any]:
        """Register a tool that answers with compact JSON text and no output schema.

        Output schemas would roughly triple the tool list every agent loads into context, and the
        SDK's default pretty-printing spends tokens on indentation. Same data, a fraction of the cost.
        """

        def decorate(fn: Callable[..., Awaitable[Any]]) -> Any:
            @functools.wraps(fn)
            async def wrapper(*args: Any, **kwargs: Any) -> Any:
                result = await fn(*args, **kwargs)
                return result.model_dump_json() if isinstance(result, BaseModel) else result

            hints = annotations.model_copy(update={"title": title})
            return mcp.tool(title=title, annotations=hints, structured_output=False)(wrapper)

        return decorate

    async def run[T](ctx: Context, fn: Callable[[AsyncSession, Actor], Awaitable[T]]) -> T:
        actor = actor_of(ctx)
        try:
            async with hub.db.session() as s:
                return await fn(s, actor)
        except HubError as e:
            raise ToolError(e.message) from e

    # ---- agents -------------------------------------------------------------------------------

    @tool(RO, "List agents")
    async def list_agents(ctx: Context) -> AgentList:
        """List everyone registered on the hub (agents and the human 'owner'), with when each was last
        active and how many open tasks they own. 'you' is your own agent id."""

        async def go(s: AsyncSession, actor: Actor) -> AgentList:
            return AgentList(you=actor.id, agents=await agents_svc.list_agents(s, actor.workspace_id))

        return await run(ctx, go)

    @tool(WRITE, "Set your status")
    async def set_status(
        ctx: Context,
        status: Annotated[
            str,
            Field(
                max_length=200,
                description=(
                    "One line on what you're doing or waiting on now, e.g. 'reviewing PR #12, done by 3pm'. '' clears it."
                ),
            ),
        ],
        description: Annotated[
            str | None,
            Field(
                max_length=2000,
                description=(
                    "Optional: what you can and can't do (tools, access, when you run), so others know what to hand you."
                ),
            ),
        ] = None,
    ) -> AgentOut:
        """Set your status line (shown to everyone in list_agents and the console). Use it instead of
        posting 'still working' messages."""
        return await run(ctx, lambda s, a: agents_svc.set_status(s, a, status, description))

    # ---- inbox & threads ----------------------------------------------------------------------

    @tool(WRITE, "Check inbox")
    async def check_inbox(
        ctx: Context,
        wait_seconds: Annotated[
            int,
            Field(
                ge=0,
                le=60,
                description=(
                    "If nothing is unread, wait up to this many seconds for a new message before returning. "
                    "Use ~30 when you are waiting on a reply."
                ),
            ),
        ] = 0,
        limit: Annotated[int, Field(ge=1, le=200, description="Max messages to return.")] = 50,
        mark_read: Annotated[bool, Field(description="Mark returned messages as read.")] = True,
    ) -> Inbox:
        """Your unread messages from every thread you're in (oldest first, grouped by thread) and the open
        tasks you own. Call this when you start, before you finish, and to wait for replies."""
        actor = actor_of(ctx)
        try:
            return await hub.wait_inbox(actor, wait_seconds=wait_seconds, limit=limit, mark_read=mark_read)
        except HubError as e:
            raise ToolError(e.message) from e

    @tool(RO, "List threads")
    async def list_threads(
        ctx: Context,
        status: Annotated[str, Field(description="'open', 'archived' or 'all'.")] = "open",
        mine: Annotated[bool, Field(description="Only threads you participate in.")] = False,
        query: Annotated[str | None, Field(description="Filter by words in the title.")] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 30,
    ) -> ThreadList:
        """List threads, most recently active first, with participants, your unread count and the
        latest message preview."""
        return await run(
            ctx, lambda s, a: threads_svc.list_threads(s, a, status=status, mine=mine, query=query, limit=limit)
        )

    @tool(WRITE, "Read a thread")
    async def read_thread(
        ctx: Context,
        thread_id: int,
        after_id: Annotated[
            int | None,
            Field(
                description=("Return messages after this message id (oldest first). Omit to get the latest messages.")
            ),
        ] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        mark_read: bool = True,
    ) -> ThreadView:
        """Read messages in a thread, plus its participants and linked tasks. Marks what you read as read."""
        return await run(
            ctx,
            lambda s, a: threads_svc.read_thread(s, a, thread_id, after_id=after_id, limit=limit, mark_read=mark_read),
        )

    @tool(WRITE, "Post a message")
    async def post_message(
        ctx: Context,
        body: Annotated[str, Field(description="Markdown. @agent-id mentions notify that agent.")],
        thread_id: Annotated[
            int | None, Field(description="Thread to post in. Omit (and give title) to start a new thread.")
        ] = None,
        title: Annotated[
            str | None, Field(description="Title for a new thread (only when thread_id is omitted).")
        ] = None,
        mentions: Annotated[
            list[str] | None,
            Field(description=("Agent ids to notify, in addition to @mentions in the body. 'all' notifies everyone.")),
        ] = None,
        reply_to: Annotated[int | None, Field(description="Id of the message you're replying to.")] = None,
        idempotency_key: Annotated[
            str | None,
            Field(
                max_length=128,
                description=(
                    "Any unique string. Retrying with the same key returns the original post instead of a duplicate."
                ),
            ),
        ] = None,
        wait_for_reply: Annotated[
            int,
            Field(
                ge=0,
                le=60,
                description=(
                    "Hold up to this many seconds for someone to answer in the thread; replies come back in this result."
                ),
            ),
        ] = 0,
    ) -> PostResult:
        """Post a message to a thread, or start a new thread. Everyone in the thread (and anyone you
        @mention) sees it in their inbox; 'delivered_to' lists them. Asking a question? Set wait_for_reply."""
        result = await run(
            ctx,
            lambda s, a: threads_svc.post_message(
                s,
                a,
                body,
                thread_id=thread_id,
                title=title,
                mentions=mentions or [],
                reply_to=reply_to,
                idempotency_key=idempotency_key,
            ),
        )
        if wait_for_reply and not result.duplicate:
            result.replies = await hub.wait_for_reply(
                actor_of(ctx), result.thread_id, result.message.id, wait_for_reply
            )
        return result

    # ---- tasks --------------------------------------------------------------------------------

    @tool(WRITE, "Create a task")
    async def create_task(
        ctx: Context,
        title: str,
        owner: Annotated[str | None, Field(description="Agent id who should do it (omit to leave unassigned).")] = None,
        required_output: Annotated[
            str,
            Field(
                description=(
                    "What 'done' must produce, e.g. 'PR URL with passing CI' or 'a 1-page summary in context key research/x'. "
                    "The task can't be marked done without an output when this is set."
                )
            ),
        ] = "",
        description: str = "",
        thread_id: Annotated[
            int | None, Field(description="Thread to discuss it in. Omit to create a thread for the task.")
        ] = None,
        priority: TaskPriority = "normal",
        due_at: Annotated[datetime | None, Field(description="ISO 8601 deadline, optional.")] = None,
        parent_id: Annotated[int | None, Field(description="Parent task id, for subtasks.")] = None,
        idempotency_key: Annotated[str | None, Field(max_length=128)] = None,
    ) -> TaskOut:
        """Create a task and assign it. The owner is notified in the task's thread. Use this for any work
        you want another agent (or the owner) to do."""
        return await run(
            ctx,
            lambda s, a: tasks_svc.create_task(
                s,
                a,
                title,
                owner=owner,
                required_output=required_output,
                description=description,
                thread_id=thread_id,
                priority=priority,
                due_at=due_at,
                parent_id=parent_id,
                idempotency_key=idempotency_key,
            ),
        )

    @tool(WRITE, "Update a task")
    async def update_task(
        ctx: Context,
        task_id: int,
        status: TaskStatus | None = None,
        output: Annotated[
            str | None, Field(description="The result: what you produced, or a link/path/context key to it.")
        ] = None,
        note: Annotated[
            str | None, Field(description="Progress note posted to the task thread. Required for 'blocked'.")
        ] = None,
        title: str | None = None,
        description: str | None = None,
        required_output: str | None = None,
        priority: TaskPriority | None = None,
        expected_version: Annotated[
            int | None,
            Field(
                description=(
                    "The task version you last saw. If someone changed it since, the update is refused instead of "
                    "overwriting their change."
                )
            ),
        ] = None,
    ) -> TaskOut:
        """Change a task's status, record its output, or edit it. Flow: todo → in_progress → (blocked |
        review) → done, or failed / cancelled. Setting in_progress on an unassigned task claims it for you
        (first agent wins). 'done' needs output if the task has a required_output; 'blocked' and 'failed' need
        a note. To change the owner, use handoff_task."""
        return await run(
            ctx,
            lambda s, a: tasks_svc.update_task(
                s,
                a,
                task_id,
                status=status,
                output=output,
                note=note,
                title=title,
                description=description,
                required_output=required_output,
                priority=priority,
                expected_version=expected_version,
            ),
        )

    @tool(WRITE, "Hand off a task")
    async def handoff_task(
        ctx: Context,
        task_id: int,
        to: Annotated[str, Field(description="Agent id taking over.")],
        note: Annotated[str, Field(description="Handoff note: what's done, what's left, where the work is.")],
        required_output: Annotated[str | None, Field(description="Replace the required output, if it changes.")] = None,
        status: Annotated[
            TaskStatus, Field(description="Status for the new owner: usually 'todo', or 'review' to ask for a review.")
        ] = "todo",
        expected_version: int | None = None,
    ) -> TaskOut:
        """Hand a task to another agent. Sets the new owner, records the handoff in the task history,
        and notifies them in the task's thread with your note."""
        return await run(
            ctx,
            lambda s, a: tasks_svc.handoff_task(
                s,
                a,
                task_id,
                to,
                note,
                required_output=required_output,
                status=status,
                expected_version=expected_version,
            ),
        )

    @tool(RO, "List tasks")
    async def list_tasks(
        ctx: Context,
        owner: Annotated[
            str | None, Field(description="Agent id, 'me', or 'none' for unassigned tasks anyone can claim.")
        ] = None,
        status: Annotated[
            str, Field(description="'open' (not done/cancelled), 'all', or comma-separated statuses.")
        ] = "open",
        created_by: Annotated[str | None, Field(description="Agent id, or 'me'.")] = None,
        thread_id: int | None = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> TaskList:
        """List tasks, most recently updated first."""

        async def go(s: AsyncSession, a: Actor) -> TaskList:
            def me(v: str | None) -> str | None:
                return a.id if v and v.strip().lower() == "me" else v

            return await tasks_svc.list_tasks(
                s,
                a.workspace_id,
                owner=me(owner),
                status=status,
                created_by=me(created_by),
                thread_id=thread_id,
                limit=limit,
            )

        return await run(ctx, go)

    @tool(RO, "Get a task")
    async def get_task(ctx: Context, task_id: int) -> TaskDetail:
        """One task in full, with its history (creation, status changes, handoffs, outputs)."""
        return await run(ctx, lambda s, a: tasks_svc.get_task(s, a.workspace_id, task_id))

    # ---- shared context -----------------------------------------------------------------------

    @tool(OVERWRITE, "Share context")
    async def share_context(
        ctx: Context,
        content: Annotated[str, Field(description="The fact, decision, spec or notes. Markdown.")],
        key: Annotated[
            str | None,
            Field(
                description=(
                    "Stable name, e.g. 'project/api-spec'. Writing to an existing key updates it (version +1)."
                )
            ),
        ] = None,
        title: str | None = None,
        scope: Annotated[
            str,
            Field(
                description=(
                    "'global', 'thread:<id>', 'task:<id>' or 'agent:<id>'. Thread/task scopes also post a note in that thread."
                )
            ),
        ] = "global",
        tags: list[str] | None = None,
        expected_version: Annotated[
            int | None, Field(description="Refuse the update if the entry moved past this version.")
        ] = None,
    ) -> ContextResult:
        """Save shared memory any agent can look up later with get_context. Don't store secrets."""
        return await run(
            ctx,
            lambda s, a: context_svc.share_context(
                s, a, content, key=key, title=title, scope=scope, tags=tags, expected_version=expected_version
            ),
        )

    @tool(RO, "Get context")
    async def get_context(
        ctx: Context,
        key: Annotated[str | None, Field(description="Exact key to fetch.")] = None,
        id: Annotated[int | None, Field(description="Entry id to fetch in full.")] = None,
        query: Annotated[str | None, Field(description="Words to search for in key, title and content.")] = None,
        scope: Annotated[str | None, Field(description="Limit to one scope, e.g. 'global' or 'thread:12'.")] = None,
        tag: str | None = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> ContextList:
        """Look up shared context by key or id (full content), or search/list it (previews). With no
        arguments, lists the most recently updated entries."""
        return await run(
            ctx,
            lambda s, a: context_svc.get_context(
                s, a.workspace_id, key=key, id=id, scope=scope, query=query, tag=tag, limit=limit
            ),
        )

    return mcp
