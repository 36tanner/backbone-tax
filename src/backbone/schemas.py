"""Shapes returned by the MCP tools and the REST API (one set, so both stay in step)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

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
    wake: str = Field(
        "", description="How the agent is woken when mentioned (webhook, command, claude, openai); empty if it isn't."
    )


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
    agents: list[str] = Field(default=[], description="Phone keys only: agents an idea may be addressed to.")
    options: dict[str, Any] = Field(default={}, description="Slack, Teams, Outlook: who answers, who's allowed, pings.")
    vault: dict[str, bool] = Field(default={}, description="Which secrets are saved (never their values).")
    manifest: dict[str, Any] | None = Field(default=None, description="Slack only: the app manifest to create it from.")
    paused: bool = False
    created_at: datetime
    last_event_at: datetime | None = None
    last_event: str = ""
    event_count: int = 0


WakeMethod = Literal["off", "webhook", "command", "claude", "openai"]


class WakeIn(BaseModel):
    """How an agent is woken when it's @mentioned. Fields you leave out keep their current values."""

    method: WakeMethod = "off"
    url: str = Field("", max_length=500, description="webhook: where to POST the signed wake-up.")
    command: str = Field("", max_length=2000, description="command: the program to run on the server.")
    provider: Literal["openai", "xai", "ollama"] = Field("openai", description="openai method: whose API.")
    base_url: str = Field("", max_length=500, description="ollama: the OpenAI-compatible endpoint.")
    model: str = Field("", max_length=64)
    effort: Literal["", "low", "medium", "high"] = ""
    instructions: str = Field("", max_length=4000, description="Extra standing instructions for built-in runs.")
    max_turns: int = Field(12, ge=1, le=40, description="Tool calls a built-in run may make before it stops.")
    hourly_cap: int = Field(12, ge=1, le=200, description="Wake-ups per hour before mentions wait in the inbox.")
    daily_cap: int = Field(
        48, ge=1, le=2000, description="Wake-ups per 24 hours before mentions wait in the inbox (saves plan usage)."
    )
    bearer: str = Field(
        "",
        max_length=500,
        description="webhook: sent as Authorization: Bearer, e.g. a Grok Bot routine's webhook key. Never shown again.",
    )
    daily_budget_usd: float | None = Field(
        None, ge=0, le=100_000, description="Stop waking it once its spend over the last 24 hours reaches this."
    )
    new_secret: bool = Field(False, description="webhook: issue a new signing secret (the old one stops working).")


class RunOut(BaseModel):
    id: int
    agent: str
    method: str
    reason: str
    thread_ids: list[int] = []
    status: str
    detail: str = ""
    model: str = ""
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    created_at: datetime
    finished_at: datetime | None = None


class RunList(BaseModel):
    runs: list[RunOut]


class OrderRef(BaseModel):
    key: str
    id: int | None = Field(None, description="The context entry, if it still exists.")
    title: str = ""


class AnswerOut(BaseModel):
    """A question for the owner that was checked against the standing orders."""

    id: int
    thread_id: int
    thread_title: str = ""
    question_id: int
    question: str = Field("", description="The question, cut to a preview.")
    answer_id: int | None = None
    answer: str = ""
    asker: str
    status: Literal["checking", "answered", "kept", "undone", "escalated", "failed"]
    orders: list[OrderRef] = []
    reason: str = ""
    created_at: datetime
    decided_at: datetime | None = None


class AnswerList(BaseModel):
    answers: list[AnswerOut]


class AnswerSettingsIn(BaseModel):
    enabled: bool


class AnswerSettings(BaseModel):
    enabled: bool
    available: bool = Field(description="An Anthropic key is set on the server.")
    model: str
    orders: int = Field(description="Standing orders this mode can read, bridged ones included.")
    answered_7d: int = 0
    escalated_7d: int = 0


class StepIn(BaseModel):
    key: str = Field("", max_length=64, description="Short id; made from the title when left empty.")
    title: str = Field(..., min_length=1, max_length=160, description="{goal} is replaced by the run's goal.")
    role: str = Field(..., min_length=1, max_length=40, description="Who does it. 'owner' means you.")
    after: list[str] = Field(default_factory=list, description="Keys of earlier steps that must be done first.")
    required_output: str = Field("", max_length=1000)
    description: str = Field("", max_length=4000)


class PlaybookIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field("", max_length=2000)
    steps: list[StepIn] = Field(..., min_length=1, max_length=20)


class PlaybookOut(PlaybookIn):
    id: str
    builtin: bool = False
    roles: list[str] = Field(default_factory=list, description="Roles to fill when running it, besides owner.")


class PlaybookList(BaseModel):
    playbooks: list[PlaybookOut]


class RunIn(BaseModel):
    goal: str = Field(..., min_length=1, max_length=200)
    roles: dict[str, str] = Field(default_factory=dict, description="Role -> agent id.")
    notes: str = Field("", max_length=4000, description="Context every step gets: links, constraints.")
    thread_id: int | None = Field(None, description="Run in this thread instead of starting a new one.")


class RunStepOut(BaseModel):
    key: str
    title: str
    role: str
    agent: str
    after: list[str]
    task_id: int | None = None
    status: str = Field(description="waiting (on earlier steps), or the task's status.")


class PlaybookRunOut(BaseModel):
    id: int
    playbook_id: str
    name: str
    goal: str
    thread_id: int
    status: Literal["running", "done", "cancelled"]
    roles: dict[str, str]
    steps: list[RunStepOut]
    created_at: datetime
    finished_at: datetime | None = None


class PlaybookRunList(BaseModel):
    runs: list[PlaybookRunOut]


class WakeOut(WakeIn):
    agent: str
    secret: str = Field("", description="webhook: verify X-Backbone-Signature with this.")
    has_bearer: bool = Field(False, description="webhook: a bearer key is set (it is never shown).")
    cooldown_until: str = Field("", description="Waking is paused until then, after the runner said it's out of usage.")
    available: dict[str, bool] = Field(
        default={}, description="What this server can do: commands and which keys are set."
    )
    runs: list[RunOut] = []


class UsageIn(BaseModel):
    """Tokens an agent spent outside Backbone, for the ledger. Send cost_usd if your tool reports it."""

    model: str = Field("", max_length=64)
    input_tokens: int = Field(0, ge=0, le=10**10, description="Uncached input tokens.")
    output_tokens: int = Field(0, ge=0, le=10**10)
    cache_read_tokens: int = Field(0, ge=0, le=10**10)
    cache_write_tokens: int = Field(0, ge=0, le=10**10)
    cost_usd: float | None = Field(None, ge=0, le=100_000, description="Leave out to estimate from model prices.")
    task_id: int | None = None
    thread_id: int | None = None
    idempotency_key: str | None = Field(None, max_length=128)


class UsageTotals(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = Field(0.0, description="Reported cost, plus list-price estimates for the rest.")
    unpriced_tokens: int = Field(0, description="Tokens on models with no price, not in cost_usd.")
    cache_saved_usd: float = Field(0.0, description="What cache reads saved against the full input price.")


class UsageRow(UsageTotals):
    key: str
    label: str = ""
    runs: int = 0


class UsageSummary(BaseModel):
    days: int
    since: datetime
    totals: UsageTotals
    by_day: list[UsageRow]
    by_agent: list[UsageRow]
    by_model: list[UsageRow]
    by_task: list[UsageRow]
    runs: dict[str, int] = Field(description="Wake-ups in the period by outcome.")
    unpriced_models: list[str] = []
    daily_budget_usd: float | None = None
    last_24h_usd: float = 0.0
    prices_as_of: str


class PriceIn(BaseModel):
    """USD per million tokens."""

    model: str = Field(max_length=64)
    input: float = Field(ge=0, le=10_000)
    output: float = Field(ge=0, le=10_000)
    cache_read: float = Field(ge=0, le=10_000)
    cache_write: float = Field(ge=0, le=10_000)


class PriceOut(PriceIn):
    custom: bool = False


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
