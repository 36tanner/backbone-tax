"""The relay: what goes out to Slack, Teams and Outlook, driven by the event bus.

- Mirror: a message in a Backbone thread that's connected to a Slack or Teams thread is posted there,
  under its author's name. Messages that came from that connection aren't echoed back. Agents' posts wait
  in the outbox instead when the connection asks for approval.
- Ping: a message that @mentions the owner waits `chat_ping_delay_seconds`; if the owner still hasn't read
  it (in the console, or because a standing order answered it), it goes to the owner's Slack DM (with
  Approve / Send back when it's a review), the Teams workflow, or email. One ping per thread per quarter
  hour, so a busy thread doesn't buzz your phone all morning.
- Digest: once a day at the hour you pick, in your time zone, what needs you, if anything does.
Network calls happen outside database transactions, so a slow Slack never holds up the hub.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.chat import CHAT_KINDS, common
from backbone.chat import slack as slack_mod
from backbone.chat import teams as teams_mod
from backbone.db.models import (
    Agent,
    Integration,
    IntegrationThread,
    Mention,
    Message,
    OutboxItem,
    Participant,
    Task,
    Thread,
    Workspace,
    utcnow,
)
from backbone.schemas import OWNER_ID
from backbone.services import outbox as outbox_svc
from backbone.services import profiles as profiles_svc
from backbone.services.errors import HubError
from backbone.services.events import Event

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger("backbone.relay")

PING_GAP_SECONDS = 15 * 60
DIGEST_CHECK_SECONDS = 300
SKIP_KINDS = {"context", "system"}


@dataclass
class Out:
    """One delivery, worked out inside a transaction and sent after it."""

    integration_id: str
    kind: str
    vault: dict[str, Any]
    ws: str
    target: str  # the integration thread subject, or "" for the owner's DM / the workflow
    text: str  # markdown
    author_name: str
    thread_id: int
    thread_title: str
    task: Task | None = None
    ping: bool = False
    outbox_id: int | None = None


def mirrorable(kind: str, subject: str) -> bool:
    if kind == "slack":
        return not subject.startswith("import:")
    return kind == "teams" and subject.startswith("teams:")


class Relay:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self._tasks: set[asyncio.Task[Any]] = set()
        self._pinged: dict[tuple[str, int], float] = {}

    # ---- lifecycle ------------------------------------------------------------------------------------

    async def start(self) -> None:
        self._spawn(self._listen(), "backbone-relay")
        self._spawn(self._digests(), "backbone-digests")

    async def stop(self) -> None:
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def _spawn(self, coro: Any, name: str | None = None) -> None:
        task = asyncio.create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _listen(self) -> None:
        async with self.hub.bus.subscribe() as queue:
            while True:
                event = await queue.get()
                if event.type == "message.created":
                    self._spawn(self._guard(self._on_message(event)))

    async def _guard(self, coro: Any) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("relay failed")

    # ---- what to send ---------------------------------------------------------------------------------

    async def _connections(self, s: AsyncSession, ws: str) -> list[Integration]:
        if ws in self.hub.paused_workspaces:
            return []
        q = select(Integration).where(
            Integration.workspace_id == ws, Integration.kind.in_(CHAT_KINDS), Integration.paused_at.is_(None)
        )
        return list((await s.execute(q)).scalars())

    async def _on_message(self, event: Event) -> None:
        ws, tid, mid = event.workspace_id, event.data.get("thread_id"), event.data.get("message_id")
        if not tid or not mid:
            return
        key = self.hub.settings.effective_secret_key
        outs: list[Out] = []
        async with self.hub.db.session() as s:
            connections = await self._connections(s, ws)
            if not connections:
                return
            msg = await s.get(Message, mid)
            thread = await s.get(Thread, tid)
            if msg is None or thread is None or msg.kind in SKIP_KINDS:
                return
            author = await s.get(Agent, (ws, msg.author_id))
            author_name = (author.name if author else msg.author_id) or msg.author_id
            task = await slack_mod.task_of(s, ws, msg.task_id)
            ask_first = profiles_svc.autonomy_of(await s.get(Workspace, ws)) == "ask"
            for i in connections:
                if i.kind == "outlook" or i.agent_id == msg.author_id:
                    continue
                if msg.idempotency_key and msg.idempotency_key.startswith(f"{i.id}:"):
                    continue  # it came from this connection; don't echo it back
                vault = common.read_vault(key, i)
                for subject in await slack_mod.subjects(s, i.id, tid):
                    if not mirrorable(i.kind, subject):
                        continue
                    out = Out(i.id, i.kind, vault, ws, subject, msg.body, author_name, tid, thread.title, task)
                    # "Ask me first" holds every agent post; your own DM never needs holding.
                    held = (ask_first or common.opts(i).get("review")) and not subject.startswith("dm:")
                    if held and author is not None and author.kind == "agent":
                        item = await outbox_svc.hold(
                            s, i, thread_id=tid, message_id=mid, author=msg.author_id, target=subject, text=msg.body
                        )
                        out.outbox_id = item.id
                    outs.append(out)
        for out in outs:
            if out.outbox_id is not None:
                await self._announce_held(out)
            else:
                await self._deliver_and_record(out)
        if OWNER_ID in (event.data.get("mentions") or []) and msg.author_id != OWNER_ID:
            delay = max(0.0, self.hub.settings.chat_ping_delay_seconds)
            self._spawn(self._guard(self._ping_later(ws, tid, mid, delay)))

    # ---- sending --------------------------------------------------------------------------------------

    async def _deliver_and_record(self, out: Out) -> bool:
        try:
            await self._deliver(out)
            return True
        except (slack_mod.SlackError, HubError, OSError) as e:
            log.warning("could not post to %s %s: %s", out.kind, out.integration_id, e)
            async with self.hub.db.session() as s:
                i = await s.get(Integration, out.integration_id)
                if i is not None:
                    i.last_event_at = utcnow()
                    i.last_event = common.clip(f"Couldn't post out: {e}", 200)
            return False

    async def _deliver(self, out: Out) -> None:
        link = slack_mod.console_url(self.hub, f"/#/threads/{out.thread_id}")
        if out.kind == "slack":
            await self._deliver_slack(out, link)
        else:
            url = out.vault.get("workflow_url")
            if not url:
                raise HubError("No workflow URL saved yet.")
            if out.ping:
                title = f"{out.author_name} needs you: {out.thread_title}"
                kind = "ping"
            else:
                title = f"{out.author_name} · {out.thread_title}"
                kind = "message"
            reply_to = out.target.removeprefix("teams:") if out.target.startswith("teams:") else None
            payload = teams_mod.card(
                kind=kind,
                title=title,
                text=out.text,
                link=link,
                thread={"id": out.thread_id, "title": out.thread_title},
                reply_to=reply_to,
            )
            await teams_mod.post_workflow(self.hub, out.ws, url, payload)

    async def _deliver_slack(self, out: Out, link: str) -> None:
        token = out.vault.get("bot_token")
        if not token:
            raise HubError("No Slack bot token saved yet.")
        slack = slack_mod.Slack(self.hub, token)
        text = common.to_mrkdwn(out.text)
        if len(text) > slack_mod.TEXT_LIMIT - 200:
            text = common.clip(text, slack_mod.TEXT_LIMIT - 200) + f"\n<{link}|Read the rest in Backbone>"
        if out.target:  # a mirrored thread
            prefix, _, rest = out.target.partition(":")
            channel, _, thread_ts = (rest if prefix == "dm" else out.target).partition(":")
            blocks = None
            if prefix == "dm" and out.task is not None:
                blocks = slack_mod.decision_blocks(text, link, out.task)
            await slack.post(
                channel, text, thread_ts=thread_ts, username=common.clip(out.author_name, 80), blocks=blocks
            )
            return
        # A ping to the owner's DM: it becomes a thread there, so replying answers in Backbone.
        channel = await slack_mod.owner_dm(self.hub, slack, out.integration_id)
        if not channel:
            raise HubError("Link your Slack account first, so Backbone knows where to DM you.")
        title = f"*{common.slack_escape(out.author_name)}* needs you in *{common.slack_escape(out.thread_title)}*"
        body = f"{title}\n{common.clip(text, 2500)}"
        posted = await slack.post(channel, body, blocks=slack_mod.decision_blocks(body, link, out.task))
        async with self.hub.db.session() as s:
            subject = f"dm:{channel}:{posted.get('ts')}"[:200]
            if await s.get(IntegrationThread, (out.integration_id, subject)) is None:
                s.add(IntegrationThread(integration_id=out.integration_id, subject=subject, thread_id=out.thread_id))

    async def _announce_held(self, out: Out) -> None:
        """Tell the owner a post is waiting: in their Slack DM with Send and Discard, when there's one."""
        if out.kind != "slack" or not out.vault.get("bot_token") or out.outbox_id is None:
            return
        slack = slack_mod.Slack(self.hub, out.vault["bot_token"])
        try:
            channel = await slack_mod.owner_dm(self.hub, slack, out.integration_id)
        except slack_mod.SlackError:
            channel = None
        if not channel:
            return
        where = "your DM" if out.target.startswith("dm:") else f"<#{out.target.split(':')[0]}>"
        quoted = "\n".join(">" + line for line in common.clip(common.to_mrkdwn(out.text), 2000).splitlines())
        text = f"*{common.slack_escape(out.author_name)}* wants to post in {where}:\n{quoted}"
        try:
            await slack.post(channel, text, blocks=slack_mod.held_blocks(out.outbox_id, text))
        except slack_mod.SlackError as e:
            log.warning("could not announce a held post: %s", e)

    async def send_held(self, item_id: int, text: str | None = None) -> tuple[bool, str]:
        """Send an outbox post the owner approved (edited, if `text` is given)."""
        key = self.hub.settings.effective_secret_key
        async with self.hub.db.session() as s:
            item = await s.get(OutboxItem, item_id)
            if item is None:
                return False, "it's gone"
            outbox_svc.claim(item)  # a second click, from Slack or the console, gets "already sending"
            i = await s.get(Integration, item.integration_id)
            thread = await s.get(Thread, item.thread_id)
            author = await s.get(Agent, (item.workspace_id, item.author_id))
            if i is None or thread is None:
                return False, "its connection or thread is gone"
            out = Out(
                i.id,
                i.kind,
                common.read_vault(key, i),
                item.workspace_id,
                item.target,
                (text if text is not None else item.text).strip() or item.text,
                (author.name if author else item.author_id) or item.author_id,
                item.thread_id,
                thread.title,
            )
        ok, detail = True, ""
        try:
            await self._deliver(out)
        except (slack_mod.SlackError, HubError, OSError) as e:
            ok, detail = False, str(e)
        async with self.hub.db.session() as s:
            item = await s.get(OutboxItem, item_id)
            if item is not None and item.status == "sending":
                await outbox_svc.settle(s, item, ok, detail, text=out.text)
        return ok, detail

    # ---- pings ----------------------------------------------------------------------------------------

    async def _ping_later(self, ws: str, tid: int, mid: int, delay: float) -> None:
        if delay:
            await asyncio.sleep(delay)
        key = self.hub.settings.effective_secret_key
        outs: list[Out] = []
        async with self.hub.db.session() as s:
            seen = await s.get(Participant, (tid, OWNER_ID))
            if seen is not None and seen.last_read_id >= mid:
                return  # read in the console, or answered from a standing order
            msg, thread = await s.get(Message, mid), await s.get(Thread, tid)
            if msg is None or thread is None:
                return
            author = await s.get(Agent, (ws, msg.author_id))
            task = await slack_mod.task_of(s, ws, msg.task_id)
            now = time.monotonic()
            for i in await self._connections(s, ws):
                if not common.opts(i).get("pings"):
                    continue
                if now - self._pinged.get((i.id, tid), -1e9) < PING_GAP_SECONDS:
                    continue
                subs = await slack_mod.subjects(s, i.id, tid)
                if i.kind == "slack" and any(x.startswith("dm:") for x in subs):
                    continue  # already a thread in your DM: the message was mirrored there
                if i.kind == "teams" and any(x.startswith("teams:") for x in subs):
                    continue  # already went to the workflow as a mirrored reply
                self._pinged[(i.id, tid)] = now
                name = (author.name if author else msg.author_id) or msg.author_id
                vault = common.read_vault(key, i)
                outs.append(Out(i.id, i.kind, vault, ws, "", msg.body, name, tid, thread.title, task, ping=True))
        if len(self._pinged) > 10_000:
            self._pinged.clear()
        for out in outs:
            await self._deliver_and_record(out)

    # ---- digest ---------------------------------------------------------------------------------------

    async def _digests(self) -> None:
        while True:
            await asyncio.sleep(DIGEST_CHECK_SECONDS)
            try:
                await self.digest_due()
            except Exception:
                log.exception("digest check failed")

    async def digest_due(self, now: datetime | None = None) -> int:
        """Send today's digest for every connection whose hour has come. Returns how many went out."""
        key = self.hub.settings.effective_secret_key
        due: list[tuple[Integration, dict[str, Any], str]] = []
        async with self.hub.db.session() as s:
            rows = (
                await s.execute(
                    select(Integration).where(Integration.kind.in_(CHAT_KINDS), Integration.paused_at.is_(None))
                )
            ).scalars()
            for i in rows:
                o = common.opts(i)
                if o.get("digest_hour") is None or i.workspace_id in self.hub.paused_workspaces:
                    continue
                try:
                    tz = ZoneInfo(o.get("tz") or "UTC")
                except (ZoneInfoNotFoundError, ValueError):
                    tz = ZoneInfo("UTC")
                local = (now or datetime.now(tz)).astimezone(tz)
                if local.hour != int(o["digest_hour"]) or o.get("last_digest") == local.date().isoformat():
                    continue
                i.settings = {**o, "last_digest": local.date().isoformat()}
                due.append((i, common.read_vault(key, i), i.workspace_id))
        sent = 0
        for i, vault, ws in due:
            summary = await self.needs_summary(ws)
            if not summary["lines"]:
                continue  # nothing needs you: no message is the good news
            if await self._send_digest(i.id, i.kind, vault, ws, summary):
                sent += 1
        return sent

    async def needs_summary(self, ws: str) -> dict[str, Any]:
        """What Needs you would show, in a few lines: reviews and tasks, unread questions, stuck work, held posts."""
        lines: list[str] = []
        async with self.hub.db.session() as s:
            tasks = (
                await s.execute(
                    select(Task)
                    .where(
                        Task.workspace_id == ws,
                        Task.owner_id == OWNER_ID,
                        Task.status.in_(("todo", "in_progress", "review")),
                    )
                    .order_by(Task.updated_at.desc())
                    .limit(8)
                )
            ).scalars()
            for t in tasks:
                verb = "Review" if t.status == "review" else "Task"
                lines.append(f"{verb} #{t.id}: {t.title} (from @{t.created_by})")
            questions = (
                await s.execute(
                    select(Message, Thread.title)
                    .join(Mention, (Mention.message_id == Message.id) & (Mention.agent_id == OWNER_ID))
                    .join(Thread, Thread.id == Message.thread_id)
                    .outerjoin(
                        Participant, (Participant.thread_id == Message.thread_id) & (Participant.agent_id == OWNER_ID)
                    )
                    .where(
                        Message.workspace_id == ws,
                        Message.author_id != OWNER_ID,
                        Message.kind == "message",
                        Message.id > func.coalesce(Participant.last_read_id, 0),
                    )
                    .order_by(Message.id.desc())
                    .limit(8)
                )
            ).all()
            for m, title in questions:
                lines.append(f"@{m.author_id} asked in {title}: {common.first_line(m.body, 100)}")
            stuck = await s.scalar(
                select(func.count(Task.id)).where(Task.workspace_id == ws, Task.status.in_(("blocked", "failed")))
            )
            if stuck:
                lines.append(f"{stuck} task{'s' if stuck != 1 else ''} blocked or failed")
            held = await s.scalar(
                select(func.count(OutboxItem.id)).where(
                    OutboxItem.workspace_id == ws, OutboxItem.status.in_(("pending", "failed"))
                )
            )
            if held:
                lines.append(f"{held} agent post{'s' if held != 1 else ''} waiting for you to send")
        return {"lines": lines}

    async def _send_digest(
        self, integration_id: str, kind: str, vault: dict[str, Any], ws: str, summary: dict[str, Any]
    ) -> bool:
        lines = summary["lines"]
        n = len(lines)
        title = f"{n} thing{'s' if n != 1 else ''} need{'s' if n == 1 else ''} you"
        link = slack_mod.console_url(self.hub, "/#/needs")
        try:
            if kind == "slack":
                slack = slack_mod.Slack(self.hub, vault.get("bot_token") or "")
                channel = await slack_mod.owner_dm(self.hub, slack, integration_id)
                if not channel:
                    return False
                body = f"*{title}*\n" + "\n".join(f"• {common.slack_escape(x)}" for x in lines)
                await slack.post(channel, body, blocks=slack_mod.decision_blocks(body, link, None))
            else:
                url = vault.get("workflow_url")
                if not url:
                    return False
                payload = teams_mod.card(
                    kind="digest", title=f"Backbone: {title}", text="\n".join(f"- {x}" for x in lines), link=link
                )
                await teams_mod.post_workflow(self.hub, ws, url, payload)
            return True
        except (slack_mod.SlackError, HubError, OSError) as e:
            log.warning("digest for %s failed: %s", integration_id, e)
            return False

    # ---- test button ----------------------------------------------------------------------------------

    async def test(self, integration_id: str) -> None:
        """The console's Send test: a short message through the same path pings take."""
        key = self.hub.settings.effective_secret_key
        async with self.hub.db.session() as s:
            i = await s.get(Integration, integration_id)
            if i is None:
                raise HubError("That connection is gone.")
            vault, kind, ws = common.read_vault(key, i), i.kind, i.workspace_id
        out = Out(
            integration_id,
            kind,
            vault,
            ws,
            "",
            "This is a test from Backbone. Questions for you and reviews waiting on you will show up like this.",
            "Backbone",
            0,
            "Test",
            ping=True,
        )
        if kind == "slack":
            slack = slack_mod.Slack(self.hub, vault.get("bot_token") or "")
            channel = await slack_mod.owner_dm(self.hub, slack, integration_id)
            if not channel:
                raise HubError("Link your Slack account first (DM the bot the code), so Backbone knows where to write.")
            await slack.post(channel, f"*Backbone test*\n{common.slack_escape(out.text)}")
            return
        url = vault.get("workflow_url")
        if not url:
            raise HubError("Save the workflow URL first.")
        link = slack_mod.console_url(self.hub, "/#/needs")
        await teams_mod.post_workflow(
            self.hub, ws, url, teams_mod.card(kind="test", title="Backbone test", text=out.text, link=link)
        )
