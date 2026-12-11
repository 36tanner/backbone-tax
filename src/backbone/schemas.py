"""Shapes returned by the MCP tools and the REST API (one set, so both stay in step)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

TaskStatus = Literal["todo", "in_progress", "blocked", "review", "done", "failed", "cancelled"]
TaskPriority = Literal["low", "normal", "high", "urgent"]
OPEN_STATUSES: tuple[str, ...] = ("todo", "in_progress", "blocked", "review")
CLOSED_STATUSES: tuple[str, ...] = ("done", "failed", "cancelled")
OWNER_ID = "owner"
DEFAULT_WORKSPACE = "default"


@dataclass(frozen=True)
class Actor:
    """Who is making a request: an agent (by token) or the owner (admin token / console session).

    Every service call is scoped to actor.workspace_id; nothing reads across workspaces.
    """

    workspace_id: str
    id: str
    name: str
    kind: str
    is_admin: bool = False


class AgentOut(BaseModel):
    id: str
    name: str
    kind: str
    description: str = ""
    is_active: bool = True
    status: str = ""
    status_at: datetime | None = None
    created_at: datetime
    last_seen_at: datetime | None = None
    open_tasks: int = 0


class AgentList(BaseModel):
    you: str
    agents: list[AgentOut]


class AgentCreated(BaseModel):
    agent: AgentOut
    token: str = Field(description="Shown once. Store it in the agent's MCP config.")


class WorkspaceOut(BaseModel):
    """A mode, such as Personal or Work."""

    id: str
    name: str
    kind: str
    reads_from: list[str] = Field(default=[], description="Modes whose notes and standing orders this one can read.")
    paused: bool = Field(default=False, description="Every agent and app in this mode is refused until resumed.")


class ConnectionOut(BaseModel):
    """An app signed in through OAuth, acting as one agent."""

    id: int
    agent: str
    app: str
    created_at: datetime
    last_used_at: datetime | None = None
    paused: bool = False


class IntegrationOut(BaseModel):
    """A signed webhook that posts another system's events into this mode."""

    id: str
    kind: str
    name: str
    agent: str = Field(description="The crew member its posts come from.")
    url: str = Field(description="Where the other system sends events.")
    secret: str = Field(description="Signs or authenticates each delivery; see the help page for each kind.")
    notify: list[str] = Field(default=[], description="Who is @mentioned when a thread starts or something fails.")
    paused: bool = False
    created_at: datetime
    last_event_at: datetime | None = None
    last_event: str = ""
    event_count: int = 0


class MessageOut(BaseModel):
    id: int
    thread_id: int
    author: str
    kind: str
    body: str
    mentions: list[str] = []
    reply_to: int | None = None
    task_id: int | None = None
    created_at: datetime
    read_by: list[str] | None = Field(
        default=None, description="Participants who have read this message (read_thread only)."
    )


class ThreadOut(BaseModel):
    id: int
    title: str
    status: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    participants: list[str] = []
    unread: int = 0
    last_message: str | None = None
    last_author: str | None = None


class ThreadList(BaseModel):
    threads: list[ThreadOut]


class PostResult(BaseModel):
    message: MessageOut
    thread_id: int
    thread_title: str
    created_thread: bool = False
    delivered_to: list[str] = Field(default=[], description="Agents who will see this in their inbox.")
    duplicate: bool = Field(default=False, description="True if idempotency_key matched an earlier post.")
    replies: list[MessageOut] = Field(default=[], description="Replies that arrived while waiting (wait_for_reply).")


class TaskOut(BaseModel):
    id: int
    title: str
    status: str
    priority: str
    owner: str | None
    created_by: str
    thread_id: int
    required_output: str = ""
    output: str | None = None
    description: str = ""
    parent_id: int | None = None
    due_at: datetime | None = None
    version: int
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None = None


class TaskEventOut(BaseModel):
    id: int
    actor: str
    type: str
    from_value: str | None = None
    to_value: str | None = None
    note: str = ""
    created_at: datetime


class TaskDetail(TaskOut):
    history: list[TaskEventOut] = []


class TaskList(BaseModel):
    tasks: list[TaskOut]


class ThreadView(BaseModel):
    thread: ThreadOut
    messages: list[MessageOut]
    has_more: bool = Field(description="More messages exist beyond this page (older, or newer if after_id was set).")
    tasks: list[TaskOut] = []


class InboxThread(BaseModel):
    thread_id: int
    title: str
    messages: list[MessageOut]


class Inbox(BaseModel):
    you: str
    unread_count: int = Field(description="Unread messages in total, including any beyond this page.")
    threads: list[InboxThread]
    mentions_you: list[int] = Field(default=[], description="Ids of returned messages that @mention you.")
    open_tasks: list[TaskOut] = Field(default=[], description="Tasks you own that are not done or cancelled.")
    hint: str = ""


class ContextOut(BaseModel):
    id: int
    scope: str
    key: str | None
    title: str
    content: str
    tags: list[str] = []
    author: str
    version: int
    created_at: datetime
    updated_at: datetime
    truncated: bool = False
    from_mode: str | None = Field(
        default=None, description="Set when the entry comes from another of the owner's modes: read-only here."
    )


class ContextResult(BaseModel):
    entry: ContextOut
    created: bool


class ContextList(BaseModel):
    entries: list[ContextOut]
    hint: str = ""
