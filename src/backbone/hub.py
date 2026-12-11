"""The running hub: settings, database and event bus, plus behaviour that spans them."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING

from backbone.config import Settings
from backbone.db.engine import Database
from backbone.limits import Limiter
from backbone.schemas import DEFAULT_WORKSPACE, Actor, Inbox, MessageOut
from backbone.services import agents as agents_svc
from backbone.services import threads as threads_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.events import EventBus

if TYPE_CHECKING:
    from backbone.answerer import Answerer
    from backbone.chat.relay import Relay
    from backbone.dispatch import Dispatcher

log = logging.getLogger(__name__)
WORKSPACE_REFRESH_SECONDS = 15.0


class Hub:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.db = Database(settings.resolved_database_url)
        self.bus = EventBus()
        self.db.on_commit = self.bus.publish
        self._last_touch: dict[str, float] = {}
        # token hash -> (actor, paused reason, expiry); cleared whenever a token or pause changes.
        self.token_cache: dict[str, tuple[Actor, str | None, float]] = {}
        # account id -> (session epoch, enabled, expiry); dropped whenever an account's sessions change.
        self.account_cache: dict[str, tuple[int, bool, float]] = {}
        # Sign-in attempts per address and per email, and sign-ups per address: generous for people,
        # useless for guessing passwords.
        self.sign_in_per_ip = Limiter(30, 600)
        self.sign_in_per_email = Limiter(10, 900)
        self.sign_up_per_ip = Limiter(5, 3600)
        self.capture_limit = Limiter(60, 3600)  # ideas per phone key per hour
        self.chat_link_limit = Limiter(10, 3600)  # tries at a Slack/Teams link code, per connection
        self.slack_names: dict[str, str] = {}  # Slack user id -> display name
        # Every mode and the account that owns it (None: the server owner), oldest first, and which are
        # paused (or belong to a disabled account); refreshed whenever either changes.
        self.workspace_owner: dict[str, str | None] = {DEFAULT_WORKSPACE: None}
        self.paused_workspaces: set[str] = set()
        self._workspaces_at = 0.0
        # Wakes agents when they're mentioned; set by create_app (it needs the MCP server's tools).
        self.dispatcher: Dispatcher | None = None
        self.answerer: Answerer | None = None
        from backbone.chat.relay import Relay  # it imports services that import this module

        self.relay: Relay = Relay(self)  # Slack, Teams and Outlook out
        from backbone.autopilot import Autopilot

        self.autopilot = Autopilot(self)  # nudges quiet agents, as far as each mode's autonomy allows
        # Last value of each cumulative OpenTelemetry series, to turn it into deltas (delta exports skip this).
        self.otlp_series: dict[tuple[object, ...], float] = {}

    async def start(self) -> None:
        if self.settings.auto_migrate:
            await self.db.migrate()
        async with self.db.session() as s:
            await agents_svc.ensure_workspace(s, DEFAULT_WORKSPACE, "Personal")
        await self.refresh_workspaces()

    @property
    def workspace_ids(self) -> set[str]:
        return set(self.workspace_owner)

    def owns(self, user_id: str | None, ws: str) -> bool:
        """Whether `ws` exists and belongs to that account (None: the server owner)."""
        return ws in self.workspace_owner and self.workspace_owner[ws] == user_id

    def first_mode(self, user_id: str | None) -> str | None:
        """Where a console session lands when it names no mode."""
        if user_id is None and DEFAULT_WORKSPACE in self.workspace_owner:
            return DEFAULT_WORKSPACE
        return next((ws for ws, owner in self.workspace_owner.items() if owner == user_id), None)

    def hosted(self, ws: str) -> bool:
        """The mode belongs to an account rather than the server owner."""
        return self.workspace_owner.get(ws) is not None

    async def refresh_workspaces(self) -> None:
        async with self.db.session() as s:
            self.workspace_owner = dict(await workspaces_svc.owners(s))
            self.paused_workspaces = await workspaces_svc.paused_ids(s)
        self._workspaces_at = time.monotonic()

    async def maybe_refresh_workspaces(self) -> None:
        """Pick up modes created or paused elsewhere (the CLI, another worker) within a few seconds."""
        if time.monotonic() - self._workspaces_at > WORKSPACE_REFRESH_SECONDS:
            await self.refresh_workspaces()

    async def stop(self) -> None:
        await self.db.dispose()

    async def touch(self, actor: Actor) -> None:
        """Update last_seen without a write on every request."""
        key = f"{actor.workspace_id}/{actor.id}"
        now = time.monotonic()
        if now - self._last_touch.get(key, 0.0) < agents_svc.SEEN_THROTTLE.total_seconds():
            return
        self._last_touch[key] = now
        try:
            async with self.db.session() as s:
                await agents_svc.touch(s, actor.workspace_id, actor.id)
        except Exception:  # presence is best effort; never fail a request over it
            log.exception("could not update last_seen for %s", key)

    def _clamp_wait(self, seconds: float | None) -> float:
        return max(0.0, min(float(seconds or 0), float(self.settings.max_wait_seconds)))

    async def wait_inbox(
        self, actor: Actor, *, wait_seconds: float = 0, limit: int | None = 50, mark_read: bool = True
    ) -> Inbox:
        """check_inbox with optional long-polling: returns as soon as a message for `actor` lands."""
        wait = self._clamp_wait(wait_seconds)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        # Subscribe before the first read so nothing published in between is missed.
        async with self.bus.subscribe() as queue:
            while True:
                async with self.db.session() as s:
                    result = await threads_svc.inbox(s, actor, limit=limit, mark_read=mark_read)
                remaining = deadline - loop.time()
                if result.threads or remaining <= 0:
                    return result
                try:
                    while True:
                        event = await asyncio.wait_for(queue.get(), timeout=remaining)
                        if event.concerns(actor.workspace_id, actor.id):
                            break
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise TimeoutError
                except TimeoutError:
                    return result

    async def wait_for_reply(
        self, actor: Actor, thread_id: int, after_id: int, wait_seconds: float
    ) -> list[MessageOut]:
        """After posting, hold until someone else posts in that thread (or the wait runs out)."""
        wait = self._clamp_wait(wait_seconds)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        async with self.bus.subscribe() as queue:
            while True:
                async with self.db.session() as s:
                    replies = await threads_svc.replies_after(s, actor, thread_id, after_id)
                remaining = deadline - loop.time()
                if replies or remaining <= 0:
                    return replies
                try:
                    while True:
                        event = await asyncio.wait_for(queue.get(), timeout=remaining)
                        if (
                            event.type == "message.created"
                            and event.workspace_id == actor.workspace_id
                            and event.data.get("thread_id") == thread_id
                            and event.data.get("author") != actor.id
                        ):
                            break
                        remaining = deadline - loop.time()
                        if remaining <= 0:
                            raise TimeoutError
                except TimeoutError:
                    return []
