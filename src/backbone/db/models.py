"""Database schema. Portable across SQLite and Postgres (no dialect-specific types).

Multi-tenant from the first migration: every row belongs to a workspace, and every reference
to an agent is the pair (workspace_id, agent_id), enforced by composite foreign keys. Agent ids
like "claude-code" are unique per workspace, not globally. Services always filter by the
caller's workspace; there is no query path that crosses workspaces.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """Stores UTC; always returns timezone-aware datetimes (SQLite drops the zone)."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _agent_fk(column: str, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(["workspace_id", column], ["agents.workspace_id", "agents.id"], name=name)


def _ws_column() -> Mapped[str]:
    return mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)


class User(Base):
    """An account on a hosted server: signs in with email and password and owns its own modes.

    The server owner (the admin token) isn't a row here; their modes have no owner_user_id."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lowercased
    name: Mapped[str] = mapped_column(String(128), default="")
    password_hash: Mapped[str] = mapped_column(String(255))
    # Bumped on password change and "sign out everywhere"; console sessions carry it and die when it moves.
    session_epoch: Mapped[int] = mapped_column(Integer, default=0)
    # The account's own provider keys for wake-ups and auto-answers, encrypted with the server key.
    keys: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_sign_in_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Disabled by the server owner: can't sign in, and its modes act paused.
    disabled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Invite(Base):
    """A one-time sign-up code from the server owner, for BACKBONE_SIGNUPS=invite. Only its hash is kept."""

    __tablename__ = "invites"

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)  # only this address may use it
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    used_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class Workspace(Base):
    """A mode, such as Personal or Work: its own agents, threads, tasks and context.

    Workspaces are air-gapped. The only thing that can cross is global context (notes and
    standing orders), read-only, and only where the owner opened a WorkspaceLink.
    """

    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="personal")  # personal | work
    # Paused: every agent and app in this mode is refused (403) until the owner resumes it. Nothing is lost.
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Wake-ups stop once the mode's estimated spend over the last 24 hours reaches this. None: no budget.
    daily_budget_usd: Mapped[float | None] = mapped_column(Float, nullable=True)
    # Answer agents' routine questions from the owner's standing orders, with an undo. Off by default.
    auto_answer: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    # The account that owns this mode, on a server with accounts. None: the server owner's (the admin token).
    # No ON DELETE: deleting an account deletes its modes first (services.accounts), so a mode can never
    # fall back to the server owner.
    owner_user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)
    # Who the mode is for ({"profile": "student"}) and how much it does on its own ({"autonomy": "routine"}).
    settings: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict, nullable=True)


class WorkspaceLink(Base):
    """A one-way bridge: agents in `workspace_id` may read `source_id`'s global context. Nothing else crosses."""

    __tablename__ = "workspace_links"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Agent(Base):
    """A participant: an AI agent (authenticates with a token) or the workspace's human owner."""

    __tablename__ = "agents"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(16), default="agent")  # agent | human | integration
    description: Mapped[str] = mapped_column(Text, default="")
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # What the agent is doing right now, set by the agent itself (set_status). Replaces "still working" posts.
    status: Mapped[str] = mapped_column(String(200), default="")
    status_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # How to wake this agent when it's @mentioned (webhook, local command, Claude API, OpenAI-compatible).
    # Set by the owner; None means it only notices mentions when it next checks in. See backbone.dispatch.
    wake: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)


class Thread(Base):
    __tablename__ = "threads"
    __table_args__ = (
        _agent_fk("created_by", "fk_threads_created_by_agents"),
        Index("ix_threads_ws_updated", "workspace_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(16), default="open")  # open | archived
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_message_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Participant(Base):
    """Membership of an agent in a thread, plus its read cursor."""

    __tablename__ = "thread_participants"
    __table_args__ = (
        _agent_fk("agent_id", "fk_thread_participants_agent_agents"),
        Index("ix_thread_participants_ws_agent", "workspace_id", "agent_id"),
    )

    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    last_read_id: Mapped[int] = mapped_column(Integer, default=0)
    joined_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        _agent_fk("author_id", "fk_messages_author_agents"),
        UniqueConstraint("workspace_id", "author_id", "idempotency_key", name="uq_messages_idempotency"),
        Index("ix_messages_thread_id_id", "thread_id", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    author_id: Mapped[str] = mapped_column(String(64))
    # message | task | status | handoff | context | system
    kind: Mapped[str] = mapped_column(String(16), default="message")
    body: Mapped[str] = mapped_column(Text)
    reply_to_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id"), nullable=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Mention(Base):
    __tablename__ = "message_mentions"
    __table_args__ = (_agent_fk("agent_id", "fk_message_mentions_agent_agents"),)

    message_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))


class Task(Base):
    __tablename__ = "tasks"
    __table_args__ = (
        _agent_fk("owner_id", "fk_tasks_owner_agents"),
        _agent_fk("created_by", "fk_tasks_created_by_agents"),
        UniqueConstraint("workspace_id", "created_by", "idempotency_key", name="uq_tasks_idempotency"),
        Index("ix_tasks_ws_owner_status", "workspace_id", "owner_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    required_output: Mapped[str] = mapped_column(Text, default="")
    output: Mapped[str | None] = mapped_column(Text, nullable=True)
    # todo | in_progress | blocked | review | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(16), default="todo")
    priority: Mapped[str] = mapped_column(String(8), default="normal")  # low | normal | high | urgent
    owner_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id"), nullable=True)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    completed_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class TaskEvent(Base):
    """Append-only history of a task: who changed what, when, and why."""

    __tablename__ = "task_events"
    __table_args__ = (_agent_fk("actor_id", "fk_task_events_actor_agents"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    task_id: Mapped[int] = mapped_column(ForeignKey("tasks.id", ondelete="CASCADE"), index=True)
    actor_id: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(16))  # created | status | handoff | claim | output | edited
    from_value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    to_value: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ContextEntry(Base):
    """Shared memory: durable facts, decisions and specs any agent in the workspace can look up."""

    __tablename__ = "context_entries"
    __table_args__ = (
        _agent_fk("author_id", "fk_context_entries_author_agents"),
        UniqueConstraint("workspace_id", "scope", "key", name="uq_context_scope_key"),
        Index("ix_context_entries_ws_updated", "workspace_id", "updated_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    # global | thread:<id> | task:<id> | agent:<id>
    scope: Mapped[str] = mapped_column(String(80), default="global")
    key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    title: Mapped[str] = mapped_column(String(200), default="")
    content: Mapped[str] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    author_id: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class OAuthClient(Base):
    """An app that registered itself for OAuth sign-in (RFC 7591 dynamic registration).

    Registering grants nothing. Every sign-in still needs the owner's approval in the console,
    where they pick which agent the app acts as.
    """

    __tablename__ = "oauth_clients"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    # The full registration as the MCP SDK models it, client secret included (the SDK compares it).
    info: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class OAuthCode(Base):
    """A one-time authorization code, issued when the owner approves a sign-in. Lives ten minutes."""

    __tablename__ = "oauth_codes"
    __table_args__ = (_agent_fk("agent_id", "fk_oauth_codes_agent_agents"),)

    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.id", ondelete="CASCADE"))
    workspace_id: Mapped[str] = _ws_column()
    agent_id: Mapped[str] = mapped_column(String(64))
    # redirect_uri, redirect_uri_provided_explicitly, code_challenge, scopes, resource
    data: Mapped[dict[str, Any]] = mapped_column(JSON)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)


class OAuthGrant(Base):
    """One signed-in app acting as one agent: its current access and refresh token, both hashed.

    Refreshing rotates both tokens in place, so a row is a connection the owner can see and cut.
    """

    __tablename__ = "oauth_grants"
    __table_args__ = (
        _agent_fk("agent_id", "fk_oauth_grants_agent_agents"),
        Index("ix_oauth_grants_ws_agent", "workspace_id", "agent_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    agent_id: Mapped[str] = mapped_column(String(64))
    client_id: Mapped[str] = mapped_column(ForeignKey("oauth_clients.id", ondelete="CASCADE"), index=True)
    client_name: Mapped[str] = mapped_column(String(200), default="")
    scopes: Mapped[list[str]] = mapped_column(JSON, default=list)
    resource: Mapped[str | None] = mapped_column(String(500), nullable=True)
    access_hash: Mapped[str] = mapped_column(String(64), unique=True)
    access_expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    refresh_hash: Mapped[str] = mapped_column(String(64), unique=True)
    refresh_expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    # Paused: the app keeps its sign-in (refresh still works) but every request is refused until resumed.
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Integration(Base):
    """A signed webhook that turns events from another system (GitHub, Azure DevOps, Databricks...) into
    threads in one mode. It posts as its own crew member (kind "integration") that holds no token."""

    __tablename__ = "integrations"
    __table_args__ = (_agent_fk("agent_id", "fk_integrations_agent_agents"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # the unguessable part of /hooks/<id>
    workspace_id: Mapped[str] = _ws_column()
    agent_id: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(32))  # github | azure_devops | ... | generic | capture | slack | teams
    name: Mapped[str] = mapped_column(String(128))
    # Who gets @mentioned when a thread starts, and on events that need attention (failures, change requests).
    notify: Mapped[list[str]] = mapped_column(JSON, default=list)
    # Mixed into the signing secret, which is derived from the server key and never stored; new salt, new secret.
    salt: Mapped[str] = mapped_column(String(32))
    # Per-kind settings that aren't secret: which agents a phone key may address, a Slack connection's
    # allowlist and who answers there.
    settings: Mapped[dict[str, Any] | None] = mapped_column(JSON, default=dict, nullable=True)
    # Secrets another system gave us (a Slack bot token, a Teams workflow URL), as one JSON object
    # encrypted with a key derived from the server secret. Never sent back to the console.
    vault: Mapped[str | None] = mapped_column(Text, nullable=True)
    paused_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    last_event_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_event: Mapped[str] = mapped_column(String(200), default="")
    event_count: Mapped[int] = mapped_column(Integer, default=0)


class IntegrationThread(Base):
    """Which thread an integration's subject (a pull request, a job, a work item) lives in, so updates stack."""

    __tablename__ = "integration_threads"

    integration_id: Mapped[str] = mapped_column(ForeignKey("integrations.id", ondelete="CASCADE"), primary_key=True)
    subject: Mapped[str] = mapped_column(String(200), primary_key=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"), index=True)


class AgentRun(Base):
    """One wake-up: why an agent was woken, how, what happened and what it cost in tokens."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        _agent_fk("agent_id", "fk_agent_runs_agent_agents"),
        Index("ix_agent_runs_ws_created", "workspace_id", "created_at"),
        Index("ix_agent_runs_ws_agent_created", "workspace_id", "agent_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    agent_id: Mapped[str] = mapped_column(String(64))
    method: Mapped[str] = mapped_column(String(16))  # webhook | command | claude | openai
    reason: Mapped[str] = mapped_column(String(500), default="")
    thread_ids: Mapped[list[int]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | failed | skipped
    detail: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(64), default="")
    turns: Mapped[int] = mapped_column(Integer, default=0)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class UsageRecord(Base):
    """Tokens an agent spent: from a wake-up run here, a report over the API, or OpenTelemetry metrics.

    Cost is worked out when read, from the mode's model prices, unless the agent reported its own
    (Claude Code does). OpenTelemetry metrics are folded into one row per agent, model and hour.
    """

    __tablename__ = "usage_records"
    __table_args__ = (
        _agent_fk("agent_id", "fk_usage_records_agent_agents"),
        UniqueConstraint("workspace_id", "agent_id", "idempotency_key", name="uq_usage_records_idempotency"),
        Index("ix_usage_records_ws_created", "workspace_id", "created_at"),
        Index("ix_usage_records_ws_agent_created", "workspace_id", "agent_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    agent_id: Mapped[str] = mapped_column(String(64))
    source: Mapped[str] = mapped_column(String(16))  # run | report | otel | auto
    model: Mapped[str] = mapped_column(String(64), default="")
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    task_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    thread_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_write_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)  # as reported; None = estimate it
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ModelPrice(Base):
    """The owner's price for a model, per million tokens, overriding the built-in list price."""

    __tablename__ = "model_prices"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String(64), primary_key=True)
    input: Mapped[float] = mapped_column(Float)
    output: Mapped[float] = mapped_column(Float)
    cache_read: Mapped[float] = mapped_column(Float)
    cache_write: Mapped[float] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class AutoAnswer(Base):
    """A question for the owner that Backbone checked against the standing orders, and what it did.

    answered: replied from the orders (the owner hasn't looked yet) | kept: the owner said it was right |
    undone: the owner took it back | escalated: left for the owner, with the reason | checking | failed
    """

    __tablename__ = "auto_answers"
    __table_args__ = (
        UniqueConstraint("workspace_id", "question_id", name="uq_auto_answers_question"),
        Index("ix_auto_answers_ws_created", "workspace_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    question_id: Mapped[int] = mapped_column(ForeignKey("messages.id", ondelete="CASCADE"))
    answer_id: Mapped[int | None] = mapped_column(ForeignKey("messages.id", ondelete="SET NULL"), nullable=True)
    asker_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="checking")
    order_keys: Mapped[list[str]] = mapped_column(JSON, default=list)
    reason: Mapped[str] = mapped_column(Text, default="")
    model: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class Playbook(Base):
    """A reusable chain of tasks the owner wrote (the built-in ones live in code). Steps are JSON:
    [{key, title, role, after: [keys], required_output, description}], titles may use {goal}."""

    __tablename__ = "playbooks"

    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class PlaybookRun(Base):
    """One use of a playbook: its goal, who plays each role, and a snapshot of the steps as they were."""

    __tablename__ = "playbook_runs"
    __table_args__ = (Index("ix_playbook_runs_ws_created", "workspace_id", "created_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    playbook_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120))
    goal: Mapped[str] = mapped_column(String(200))
    notes: Mapped[str] = mapped_column(Text, default="")
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    roles: Mapped[dict[str, str]] = mapped_column(JSON, default=dict)
    steps: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)
    status: Mapped[str] = mapped_column(String(16), default="running")  # running | done | cancelled
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class PlaybookStep(Base):
    """A step of a run, and its task once it has started (None while it waits on earlier steps)."""

    __tablename__ = "playbook_steps"

    run_id: Mapped[int] = mapped_column(ForeignKey("playbook_runs.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    task_id: Mapped[int | None] = mapped_column(
        ForeignKey("tasks.id", ondelete="SET NULL"), nullable=True, unique=True, index=True
    )


class OutboxItem(Base):
    """An agent's message on its way to Slack or Teams, held for the owner to send, edit or discard
    (when that connection asks for approval), with what happened to it."""

    __tablename__ = "outbox"
    __table_args__ = (Index("ix_outbox_ws_status", "workspace_id", "status"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = _ws_column()
    integration_id: Mapped[str] = mapped_column(ForeignKey("integrations.id", ondelete="CASCADE"), index=True)
    thread_id: Mapped[int] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    message_id: Mapped[int] = mapped_column(Integer)
    author_id: Mapped[str] = mapped_column(String(64))
    target: Mapped[str] = mapped_column(String(200))  # the integration thread subject it goes to
    text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | sent | discarded | failed
    detail: Mapped[str] = mapped_column(String(500), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
