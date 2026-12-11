"""Dispatch: wake agents when someone needs them, instead of agents polling or the owner nudging.

Who wakes:
- An @mentioned agent (task assignments and handoffs arrive as mentions too).
- When the owner posts without mentioning anyone, the agents already in that thread.
Agents never wake themselves, and wake each other only with an explicit @mention.

Guards against loops and runaway cost: a burst of mentions within a few seconds becomes one run; one run
at a time per agent (mentions during a run queue one follow-up, skipped if the agent already read them);
each agent has an hourly cap, each mode has one too, and a paused agent or mode never wakes.
Single process, like the event bus it listens to.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, AgentRun, Message, Participant, Thread, Workspace, utcnow
from backbone.runners import RunResult, ToolBridge, WakeContext, claude, command, openai_compat, webhook
from backbone.schemas import OWNER_ID
from backbone.services import accounts as accounts_svc
from backbone.services import agents as agents_svc
from backbone.services import usage as usage_svc
from backbone.services import wake as wake_svc
from backbone.services.events import Event

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger(__name__)

RUNNERS: dict[str, Callable[[WakeContext], Awaitable[RunResult]]] = {
    "webhook": webhook.run,
    "command": command.run,
    "claude": claude.run,
    "openai": openai_compat.run,
}
RUN_TIMEOUT_SECONDS = 30 * 60
EXCERPT_CHARS = 300
HOUR = timedelta(hours=1)
DAY = timedelta(hours=24)

Key = tuple[str, str]  # (workspace, agent id)


@dataclass
class Pending:
    message_ids: set[int] = field(default_factory=set)
    thread_ids: set[int] = field(default_factory=set)
    manual: str | None = None  # a wake the owner asked for (Test), which skips the unread check
    handle: asyncio.TimerHandle | None = None


class Dispatcher:
    def __init__(self, hub: Hub, mcp: MCPServer) -> None:
        self.hub = hub
        self.settings = hub.settings
        self.tools = ToolBridge(mcp)
        self._pending: dict[Key, Pending] = {}
        self._active: dict[Key, asyncio.Task[None]] = {}
        self._wakeable: set[Key] = set()
        self._sem = asyncio.Semaphore(max(1, self.settings.wake_concurrency))
        self._listener: asyncio.Task[None] | None = None

    # ---- lifecycle --------------------------------------------------------------------------------

    async def start(self) -> None:
        if not self.settings.wake_enabled:
            return
        await self.refresh()
        self._listener = asyncio.create_task(self._listen(), name="backbone-dispatch")

    async def stop(self) -> None:
        for p in self._pending.values():
            if p.handle:
                p.handle.cancel()
        self._pending.clear()
        tasks = [t for t in (self._listener, *self._active.values()) if t]
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def refresh(self) -> None:
        """Re-read which agents have a wake method; call after changing one."""
        async with self.hub.db.session() as s:
            rows = await s.scalars(select(Agent).where(Agent.kind == "agent"))
            self._wakeable = {(a.workspace_id, a.id) for a in rows if wake_svc.method_of(a)}

    # ---- intake -----------------------------------------------------------------------------------

    async def _listen(self) -> None:
        async with self.hub.bus.subscribe() as queue:
            while True:
                event = await queue.get()
                try:
                    self._on_event(event)
                except Exception:
                    log.exception("dispatch could not handle %s", event.type)

    def _on_event(self, event: Event) -> None:
        if event.type != "message.created":
            return
        author = event.data.get("author")
        targets = set(event.data.get("mentions") or ())
        if author == OWNER_ID and not targets and event.data.get("kind") == "message":
            targets = set(event.notify)
        for agent_id in targets - {author}:
            key = (event.workspace_id, agent_id)
            if key in self._wakeable:
                self._queue(key, event.data.get("thread_id"), event.data.get("message_id"))

    def wake_now(self, ws: str, agent_id: str, reason: str) -> None:
        """Wake an agent right away, even with nothing unread (the console's Test button)."""
        self._queue((ws, agent_id), None, None, manual=reason)

    def _queue(self, key: Key, thread_id: int | None, message_id: int | None, manual: str | None = None) -> None:
        p = self._pending.setdefault(key, Pending())
        if thread_id:
            p.thread_ids.add(thread_id)
        if message_id:
            p.message_ids.add(message_id)
        if manual:
            p.manual = manual
        if key in self._active:
            return  # the running worker picks this up when its current run ends
        if p.handle is None or manual:
            if p.handle:
                p.handle.cancel()
            delay = 0 if manual else self.settings.wake_debounce_seconds
            p.handle = asyncio.get_running_loop().call_later(delay, self._launch, key)

    def _launch(self, key: Key) -> None:
        if key not in self._active and key in self._pending:
            self._active[key] = asyncio.create_task(self._worker(key), name=f"wake-{key[0]}-{key[1]}")

    async def _worker(self, key: Key) -> None:
        try:
            while (p := self._pending.pop(key, None)) is not None:
                if p.handle:
                    p.handle.cancel()
                async with self._sem:
                    await self._run(key, p)
        finally:
            self._active.pop(key, None)
            if key in self._pending:  # queued between the last pop and here
                self._launch(key)

    # ---- one run ----------------------------------------------------------------------------------

    async def _run(self, key: Key, p: Pending) -> None:
        ws, agent_id = key
        try:
            prepared = await self._prepare(ws, agent_id, p)
        except Exception:
            log.exception("could not prepare a wake-up for %s/%s", ws, agent_id)
            return
        if prepared is None:
            return
        ctx, method = prepared
        await self.hub.touch(ctx.actor)  # a run is the agent at work, so it shows as on deck
        try:
            result = await asyncio.wait_for(RUNNERS[method](ctx), timeout=RUN_TIMEOUT_SECONDS)
        except TimeoutError:
            result = RunResult("failed", f"Stopped after {RUN_TIMEOUT_SECONDS // 60} minutes.")
        except asyncio.CancelledError:
            await self._finish(ctx.run_id, RunResult("failed", "The server stopped during the run."))
            raise
        except Exception as e:
            log.exception("wake-up run %s failed", ctx.run_id)
            result = RunResult("failed", f"{type(e).__name__}: {e}")
        await self._finish(ctx.run_id, result)

    async def _prepare(self, ws: str, agent_id: str, p: Pending) -> tuple[WakeContext, str] | None:
        """Checks and bookkeeping before a run; None when this wake-up shouldn't happen."""
        async with self.hub.db.session() as s:
            agent = await s.get(Agent, (ws, agent_id))
            if agent is None or agent.kind != "agent" or not agent.is_active or ws in self.hub.paused_workspaces:
                return None
            method = wake_svc.method_of(agent)
            if not method:
                return None
            cfg = dict(agent.wake or {})
            message_ids = sorted(p.message_ids)
            if not p.manual:
                message_ids = await _unread(s, ws, agent_id, message_ids)
                if not message_ids:
                    return None  # it already saw them (it was working anyway, or a previous run read them)
            messages = await _excerpts(s, ws, message_ids)
            threads = {m["thread_id"]: m["thread_title"] for m in messages}
            reason = p.manual or _reason(messages)
            run = AgentRun(
                workspace_id=ws,
                agent_id=agent_id,
                method=method,
                reason=reason[:500],
                thread_ids=sorted(threads),
                model=cfg.get("model", "") if method in ("claude", "openai") else "",
                task_id=next((m["task_id"] for m in messages if m["task_id"]), None),
            )
            skipped = await self._over_cap(s, ws, agent_id, cfg)
            if not skipped and not p.manual:
                skipped = await _too_many_hops(s, ws, sorted(threads), self.settings.wake_thread_hops)
            if skipped:
                run.status, run.detail, run.finished_at = "skipped", skipped, utcnow()
            s.add(run)
            await s.flush()
            wake_svc.record(s, run)
            if skipped:
                return None
            keys = await accounts_svc.provider_keys(s, self.settings, ws)
            if method == "command" and keys.hosted:
                return None  # an account's mode never runs commands, whatever was stored
            ctx = WakeContext(
                hub=self.hub,
                keys=keys,
                tools=self.tools,
                actor=agents_svc.actor_of(agent),
                agent_name=agent.name,
                config=cfg,
                run_id=run.id,
                reason=reason,
                threads=[{"id": tid, "title": title} for tid, title in sorted(threads.items())],
                messages=messages,
            )
        return ctx, method

    async def _over_cap(self, s: AsyncSession, ws: str, agent_id: str, cfg: dict[str, Any]) -> str | None:
        """Why this wake-up must wait (a cap or budget is reached), or None."""
        until = wake_svc.cooling_until(cfg)
        if until:
            return f"@{agent_id} is out of usage until {until} (its runner said so). The mention waits in its inbox."
        day_cap = int(cfg.get("daily_cap") or 48)
        if await wake_svc.runs_since(s, ws, DAY, agent_id) >= day_cap:
            return f"@{agent_id} already woke {day_cap} times in 24 hours (its cap). The mention waits in its inbox."
        agent_cap = int(cfg.get("hourly_cap") or 12)
        if await wake_svc.runs_since(s, ws, HOUR, agent_id) >= agent_cap:
            return f"@{agent_id} already woke {agent_cap} times this hour (its cap). The mention waits in its inbox."
        limit = self.settings.wake_hourly_limit
        if await wake_svc.runs_since(s, ws, HOUR) >= limit:
            return f"This mode reached {limit} wake-ups this hour (BACKBONE_WAKE_HOURLY_LIMIT)."
        budget = float(cfg.get("daily_budget_usd") or 0)
        if budget:
            spent = await usage_svc.spend_since(s, ws, usage_svc.DAY, agent_id)
            if spent >= budget:
                return f"@{agent_id} spent ${spent:.2f} in the last 24 hours; its budget is ${budget:.2f}."
        workspace = await s.get(Workspace, ws)
        mode_budget = workspace.daily_budget_usd if workspace else None
        if mode_budget:
            spent = await usage_svc.spend_since(s, ws, usage_svc.DAY)
            if spent >= mode_budget:
                return f"This mode spent ${spent:.2f} in the last 24 hours; its budget is ${mode_budget:.2f}."
        return None

    async def _finish(self, run_id: int, result: RunResult) -> None:
        async with self.hub.db.session() as s:
            run = await s.get(AgentRun, run_id)
            if run is None:
                return
            run.status = result.status
            run.detail = result.detail[:4000]
            run.model = (result.model or run.model)[:64]
            run.turns = result.turns
            run.input_tokens = result.input_tokens
            run.output_tokens = result.output_tokens
            run.cache_read_tokens = result.cache_read_tokens
            run.cache_write_tokens = result.cache_write_tokens
            run.finished_at = utcnow()
            usage_svc.from_run(s, run)
            wake_svc.record(s, run)
            if result.cooldown_seconds:
                agent = await s.get(Agent, (run.workspace_id, run.agent_id))
                if agent is not None:
                    wake_svc.start_cooldown(agent, result.cooldown_seconds)


async def _unread(s: AsyncSession, ws: str, agent_id: str, message_ids: list[int]) -> list[int]:
    """The messages the agent hasn't read yet (its read cursor in their thread is behind them)."""
    if not message_ids:
        return []
    rows = await s.execute(
        select(Message.id)
        .join(
            Participant,
            (Participant.thread_id == Message.thread_id) & (Participant.agent_id == agent_id),
            isouter=True,
        )
        .where(
            Message.workspace_id == ws,
            Message.id.in_(message_ids),
            (Participant.last_read_id.is_(None)) | (Participant.last_read_id < Message.id),
        )
    )
    return sorted(r[0] for r in rows)


async def _excerpts(s: AsyncSession, ws: str, message_ids: list[int]) -> list[dict[str, object]]:
    if not message_ids:
        return []
    rows = await s.execute(
        select(Message.id, Message.thread_id, Message.author_id, Message.body, Message.task_id, Thread.title)
        .join(Thread, Thread.id == Message.thread_id)
        .where(Message.workspace_id == ws, Message.id.in_(message_ids))
        .order_by(Message.id)
    )
    out = []
    for mid, tid, author, body, task_id, title in rows:
        text = " ".join(body.split())
        out.append(
            {
                "id": mid,
                "thread_id": tid,
                "thread_title": title,
                "author": author,
                "task_id": task_id,
                "excerpt": text if len(text) <= EXCERPT_CHARS else text[:EXCERPT_CHARS] + "…",
            }
        )
    return out


async def _too_many_hops(s: AsyncSession, ws: str, thread_ids: list[int], limit: int) -> str | None:
    """Agents talking among themselves without the owner: after `limit` agent messages in a row in a
    thread, stop waking anyone for it until the owner posts there. Stops ping-pong burning usage."""
    if limit <= 0:
        return None
    for tid in thread_ids:
        rows = await s.scalars(
            select(Message.author_id)
            .where(Message.workspace_id == ws, Message.thread_id == tid)
            .order_by(Message.id.desc())
            .limit(limit)
        )
        authors = list(rows)
        if len(authors) >= limit and OWNER_ID not in authors:
            return (
                f"Thread #{tid} has {limit} agent messages in a row without you, so agents stop waking for it "
                "until you reply there."
            )
    return None


def _reason(messages: list[dict[str, object]]) -> str:
    authors = sorted({f"@{m['author']}" for m in messages})
    threads = {m["thread_id"] for m in messages}
    who = ", ".join(authors) if authors else "Someone"
    where = "a thread" if len(threads) == 1 else f"{len(threads)} threads"
    return f"{who} needs you in {where} ({len(messages)} new message{'s' if len(messages) != 1 else ''})."
