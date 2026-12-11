"""Slack: a Slack app the owner creates from a manifest Backbone writes, pointed at /hooks/<id>.

In: Events API (app_mention, thread replies, DMs) and interactivity (buttons, the "Send to Backbone"
message shortcut, the send-back form), every request checked against the app's signing secret and a
five-minute clock window before anything is read.
Out: chat.postMessage with the bot token, under the agent's name (chat:write.customize).

Thread subjects (integration_threads) say where a Backbone thread is mirrored:
  "C0123:1700000000.000100"  a channel thread, mirrored both ways
  "dm:D0123:1700000000.0001" a thread in your DM with the bot (pings, things you started there)
  "import:C0123:ts"          a message brought in with the shortcut; never mirrored back
"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, urlsplit

import httpx2
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.background import BackgroundTask
from starlette.responses import JSONResponse, Response

from backbone.chat import common
from backbone.db.models import Integration, IntegrationThread, Task, utcnow
from backbone.schemas import OWNER_ID
from backbone.services import agents as agents_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc
from backbone.services.answers import owner_in
from backbone.services.errors import HubError, NotFound

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger("backbone.slack")

CLOCK_SKEW = 300
TEXT_LIMIT = 3500
SCOPES = [
    "app_mentions:read",
    "channels:history",
    "groups:history",
    "im:history",
    "im:write",
    "chat:write",
    "chat:write.customize",
    "users:read",
    "commands",
]


class SlackError(HubError):
    status_code = 502

    pass


def console_url(hub: Hub, path: str) -> str:
    return hub.settings.public_base("https", None) + path


def manifest(name: str, url: str) -> dict[str, Any]:
    """The Slack app manifest for this connection: paste it at api.slack.com/apps → Create New App."""
    return {
        "display_information": {
            "name": name[:35] or "Backbone",
            "description": "Your AI crew in Slack: mention it to hand a thread to an agent.",
            "background_color": "#1b45a8",
        },
        "features": {
            "app_home": {
                "home_tab_enabled": False,
                "messages_tab_enabled": True,
                "messages_tab_read_only_enabled": False,
            },
            "bot_user": {"display_name": (name[:80] or "Backbone"), "always_online": True},
            "shortcuts": [
                {
                    "name": "Send to Backbone",
                    "type": "message",
                    "callback_id": "send_to_backbone",
                    "description": "Hand this message to your crew",
                }
            ],
        },
        "oauth_config": {"scopes": {"bot": SCOPES}},
        "settings": {
            "event_subscriptions": {
                "request_url": url,
                "bot_events": ["app_mention", "message.channels", "message.groups", "message.im"],
            },
            "interactivity": {"is_enabled": True, "request_url": url},
            "org_deploy_enabled": False,
            "socket_mode_enabled": False,
            "token_rotation_enabled": False,
        },
    }


def verified(signing_secret: str, headers: dict[str, str], raw: bytes, now: float | None = None) -> bool:
    ts = headers.get("x-slack-request-timestamp", "")
    sig = headers.get("x-slack-signature", "")
    if not ts.isdigit() or not sig.startswith("v0=") or abs((now or time.time()) - int(ts)) > CLOCK_SKEW:
        return False
    expected = "v0=" + hmac.new(signing_secret.encode(), b"v0:" + ts.encode() + b":" + raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig)


class Slack:
    """A small Slack Web API client for one bot token."""

    def __init__(self, hub: Hub, token: str) -> None:
        self.base = hub.settings.slack_api_url.rstrip("/")
        self.token = token
        self.names = hub.slack_names

    async def call(self, method: str, **params: Any) -> dict[str, Any]:
        try:
            async with httpx2.AsyncClient(timeout=10) as c:
                r = await c.post(
                    f"{self.base}/{method}",
                    json={k: v for k, v in params.items() if v is not None},
                    headers={"Authorization": f"Bearer {self.token}"},
                )
        except httpx2.HTTPError as e:
            raise SlackError(f"{method}: couldn't reach Slack ({type(e).__name__})") from e
        try:
            data = r.json()
        except ValueError as e:
            raise SlackError(f"{method}: Slack answered {r.status_code}") from e
        if not data.get("ok"):
            raise SlackError(f"{method}: {data.get('error') or r.status_code}")
        return data

    def known(self, user_id: str) -> str:
        """A name already looked up (by the prefetch step), without calling Slack: safe in a transaction."""
        return self.names.get(user_id, user_id) if user_id else "someone"

    async def user_name(self, user_id: str) -> str:
        if not user_id:
            return "someone"
        if user_id in self.names:
            return self.names[user_id]
        try:
            u = (await self.call("users.info", user=user_id)).get("user") or {}
            name = (u.get("profile") or {}).get("display_name") or u.get("real_name") or u.get("name") or user_id
        except SlackError:
            name = user_id
        if len(self.names) > 5000:
            self.names.clear()
        self.names[user_id] = name
        return name

    async def post(self, channel: str, text: str, *, thread_ts: str | None = None, **extra: Any) -> dict[str, Any]:
        return await self.call(
            "chat.postMessage",
            channel=channel,
            text=common.clip(text, TEXT_LIMIT),
            thread_ts=thread_ts,
            unfurl_links=False,
            unfurl_media=False,
            **extra,
        )


async def respond(hub: Hub, response_url: str, body: dict[str, Any]) -> None:
    """Answer an interaction through its response_url, which only ever points at Slack."""
    host = urlsplit(response_url).hostname or ""
    test_host = urlsplit(hub.settings.slack_api_url).hostname
    if not response_url.startswith("https://hooks.slack.com/") and host != test_host:
        return
    try:
        async with httpx2.AsyncClient(timeout=10) as c:
            await c.post(response_url, json=body)
    except httpx2.HTTPError as e:
        log.warning("could not answer a Slack interaction: %s", e)


# ---- Slack text to Backbone ----------------------------------------------------------------------------

_USER = re.compile(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>")
_CHANNEL = re.compile(r"<#[CG][A-Z0-9]+\|([^>]*)>")
_SPECIAL = re.compile(r"<!(here|channel|everyone)(?:\|[^>]*)?>")
_LINK = re.compile(r"<(https?://[^|>]+)(?:\|([^>]+))?>")


async def to_markdown(slack: Slack, text: str, bot_user: str | None) -> str:
    if bot_user:
        text = re.sub(rf"<@{re.escape(bot_user)}(?:\|[^>]*)?>\s*", "", text)
    for uid in set(_USER.findall(text)):
        text = re.sub(rf"<@{uid}(?:\|[^>]*)?>", f"@{slack.known(uid)}", text)
    text = _CHANNEL.sub(r"#\1", text)
    text = _SPECIAL.sub(r"@\1", text)
    text = _LINK.sub(lambda m: f"[{m.group(2)}]({m.group(1)})" if m.group(2) else m.group(1), text)
    return html.unescape(text).strip()


# ---- requests in -----------------------------------------------------------------------------------------
# Three steps, so no Slack call ever happens inside a database transaction (on SQLite every transaction
# holds the write lock): read the connection and check the signature; ask Slack for the names and links the
# message needs; then write to the database, collecting what to say back to Slack, and say it afterwards.

Effect = Callable[[], Awaitable[Any]]


def _form_payload(raw: bytes) -> dict[str, Any] | None:
    fields = parse_qs(raw.decode("utf-8", "replace"))
    if "payload" not in fields:
        return None
    try:
        return json.loads(fields["payload"][0])
    except ValueError:
        return None


async def _prefetch(slack: Slack, body: dict[str, Any]) -> None:
    ids: set[str] = set()
    if body.get("type") == "event_callback":
        ev = body.get("event") or {}
        ids |= {ev.get("user") or ""} | set(_USER.findall(ev.get("text") or ""))
    elif body.get("type") == "message_action":
        msg = body.get("message") or {}
        ids |= {(body.get("user") or {}).get("id") or "", msg.get("user") or ""} | set(
            _USER.findall(msg.get("text") or "")
        )
        try:
            got = await slack.call(
                "chat.getPermalink", channel=(body.get("channel") or {}).get("id"), message_ts=msg.get("ts")
            )
            body["_permalink"] = got.get("permalink")
        except SlackError:
            pass
    for uid in sorted(i for i in ids if i)[:20]:
        await slack.user_name(uid)


async def handle(hub: Hub, integration_id: str, headers: dict[str, str], raw: bytes) -> Response:
    async with hub.db.session() as s:
        i = await s.get(Integration, integration_id)
        if i is None:
            return JSONResponse({"detail": "Unknown hook or bad signature."}, status_code=401)
        vault, o = common.read_vault(hub.settings.effective_secret_key, i), common.opts(i)
    form = headers.get("content-type", "").startswith("application/x-www-form-urlencoded")
    body: Any = _form_payload(raw) if form else None
    if not form:
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            body = None
    if not isinstance(body, dict):
        return JSONResponse({"detail": "Not a Slack request."}, status_code=400)
    secret = vault.get("signing_secret")
    if body.get("type") == "url_verification" and (not secret or verified(secret, headers, raw)):
        # Slack checks the URL while you create the app, before you've pasted the signing secret.
        # The challenge echo says nothing about this hub; everything else waits for the secret.
        return JSONResponse({"challenge": str(body.get("challenge", ""))[:200]})
    if not secret or not verified(secret, headers, raw):
        return JSONResponse({"detail": "Unknown hook or bad signature."}, status_code=401)
    team = body.get("team_id") or (body.get("team") or {}).get("id")
    if not vault.get("bot_token") or (o.get("team_id") and team and team != o["team_id"]):
        return JSONResponse({"ok": True})

    slack = Slack(hub, vault["bot_token"])
    await _prefetch(slack, body)
    effects: list[Effect] = []
    response: Response = JSONResponse({"ok": True})
    kind = body.get("type")
    async with hub.db.session() as s:
        i = await s.get(Integration, integration_id)
        if i is None:
            return response
        if kind == "event_callback":
            await _on_event(hub, s, i, slack, body, effects)
        elif kind == "message_action":
            await _on_shortcut(hub, s, i, slack, body, effects)
        elif kind == "block_actions":
            await _on_action(hub, s, i, slack, body, effects)
        elif kind == "view_submission":
            response = await _on_view(hub, s, i, body, effects)
    if effects:  # after the answer: Slack wants one within 3 seconds and retries otherwise

        async def run_effects() -> None:
            for effect in effects:
                try:
                    await effect()
                except (HubError, httpx2.HTTPError) as e:
                    log.warning("Slack call failed for %s: %s", integration_id, e)

        response.background = BackgroundTask(run_effects)
    return response


def _record(i: Integration, what: str) -> None:
    i.last_event_at = utcnow()
    i.last_event = what[:200]
    i.event_count = (i.event_count or 0) + 1


async def _thread_for(s: AsyncSession, i: Integration, subject: str) -> int | None:
    link = await s.get(IntegrationThread, (i.id, subject[:200]))
    if link is None:
        return None
    try:
        await threads_svc.get_thread(s, i.workspace_id, link.thread_id)
    except NotFound:
        await s.delete(link)
        return None
    return link.thread_id


async def _post_in(
    s: AsyncSession,
    i: Integration,
    *,
    subject: str,
    who: common.Sender,
    raw_text: str,
    text: str,
    msg_key: str,
    mentions: list[str],
) -> int | None:
    """Post a Slack message into the thread for `subject`, starting it if needed. You post as yourself;
    anyone else is quoted, as the connection's crew member, with @handles defused."""
    thread_id = await _thread_for(s, i, subject)
    if who.owner:
        actor, body = owner_in(i.workspace_id), text
    else:
        actor = agents_svc.actor_of(await agents_svc.get_agent(s, i.workspace_id, i.agent_id))
        body = f"**{common.zero_width_handles(who.name)}** (Slack): {common.zero_width_handles(text)}"
    if not text.strip():
        return thread_id
    result = await threads_svc.post_message(
        s,
        actor,
        common.clip(body, 8000),
        thread_id=thread_id,
        title=None if thread_id else common.first_line(text, 80),
        mentions=mentions,
        idempotency_key=f"{i.id}:{msg_key}",
    )
    if thread_id is None and not result.duplicate:
        s.add(IntegrationThread(integration_id=i.id, subject=subject[:200], thread_id=result.thread_id))
    return result.thread_id


async def _on_event(
    hub: Hub, s: AsyncSession, i: Integration, slack: Slack, body: dict[str, Any], effects: list[Effect]
) -> None:
    ev = body.get("event") or {}
    etype, user = ev.get("type"), ev.get("user") or ""
    o = common.opts(i)
    if ev.get("bot_id") or ev.get("subtype") or not user or user == o.get("bot_user"):
        return  # bots (ourselves included), edits, joins: not people talking
    channel, ts = ev.get("channel") or "", ev.get("ts") or ""
    root = ev.get("thread_ts") or ts
    raw_text = ev.get("text") or ""
    who = common.sender(i, user, slack.known(user))

    if etype == "message" and ev.get("channel_type") == "im":
        await _on_dm(hub, s, i, slack, who, channel, ts, ev.get("thread_ts"), raw_text, effects)
        return
    if etype not in {"app_mention", "message"}:
        return
    subject = f"{channel}:{root}"
    linked = await _thread_for(s, i, subject)
    if etype == "message" and (linked is None or (o.get("bot_user") and f"<@{o['bot_user']}" in raw_text)):
        return  # only replies in threads we already mirror; a mention arrives as app_mention too
    if linked is None and not who.allowed:
        thread_ts = ev.get("thread_ts")
        effects.append(
            lambda: slack.call(
                "chat.postEphemeral",
                channel=channel,
                user=user,
                text="Backbone only takes requests from people its owner has allowed.",
                thread_ts=thread_ts,
            )
        )
        _record(i, f"ignored a mention from {who.name} (not allowed)")
        return
    text = await to_markdown(slack, raw_text, o.get("bot_user"))
    mentions = await common.addressed(s, i, raw_text, who)
    thread_id = await _post_in(
        s, i, subject=subject, who=who, raw_text=raw_text, text=text, msg_key=f"{channel}:{ts}", mentions=mentions
    )
    _record(i, f"message from {who.name}")
    if linked is None and thread_id:
        note = f"On it: {', '.join(f'@{m}' for m in mentions)}." if mentions else "Posted in Backbone."
        effects.append(lambda: slack.post(channel, note, thread_ts=root))


async def _on_dm(
    hub: Hub,
    s: AsyncSession,
    i: Integration,
    slack: Slack,
    who: common.Sender,
    channel: str,
    ts: str,
    thread_ts: str | None,
    raw_text: str,
    effects: list[Effect],
) -> None:
    def say(text: str) -> None:
        effects.append(lambda: slack.post(channel, text))

    m = common.LINK_MESSAGE.match(raw_text)
    if m:
        if not hub.chat_link_limit.allow(i.id):
            say("Too many tries. Wait a while and get a new code in Backbone.")
        elif common.take_link_code(hub.settings.effective_secret_key, i, m.group(1)):
            i.settings = {**common.opts(i), "owner": who.id, "owner_name": who.name, "dm": channel}
            say("Linked. You're the owner here: I'll message you when something needs you.")
            _record(i, f"linked {who.name} as the owner")
        else:
            say("That code didn't match or has expired. Get a new one in Backbone.")
        return
    if not who.owner:
        say("I only take messages from my owner here.")
        return
    if common.opts(i).get("dm") != channel:
        i.settings = {**common.opts(i), "dm": channel}
    subject = f"dm:{channel}:{thread_ts or ts}"
    text = await to_markdown(slack, raw_text, common.opts(i).get("bot_user"))
    mentions = await common.addressed(s, i, raw_text, who)
    await _post_in(
        s, i, subject=subject, who=who, raw_text=raw_text, text=text, msg_key=f"{channel}:{ts}", mentions=mentions
    )
    _record(i, "message from you")


async def _on_shortcut(
    hub: Hub, s: AsyncSession, i: Integration, slack: Slack, body: dict[str, Any], effects: list[Effect]
) -> None:
    """Send to Backbone: bring someone's message in, as a new thread for the crew. Owner only."""
    user = (body.get("user") or {}).get("id") or ""
    who = common.sender(i, user, slack.known(user))
    response_url = body.get("response_url") or ""

    def reply(text: str) -> None:
        effects.append(lambda: respond(hub, response_url, {"response_type": "ephemeral", "text": text}))

    if not who.owner:
        reply("Only the owner can send messages to Backbone.")
        return
    msg, channel = body.get("message") or {}, (body.get("channel") or {})
    author = slack.known(msg.get("user") or "") if msg.get("user") else "a bot"
    text = await to_markdown(slack, msg.get("text") or "", None)
    where = f" in #{channel.get('name')}" if channel.get("name") else ""
    lines = common.zero_width_handles(common.clip(text, 6000)).split("\n")
    quoted = "\n".join(f"> {line}" if line else ">" for line in lines)
    body_md = f"From Slack, **{common.zero_width_handles(author)}**{where}:\n\n{quoted}"
    link = body.get("_permalink")
    if isinstance(link, str) and link.startswith("https://"):
        body_md += f"\n\n[Open in Slack]({link})"
    answerer = common.opts(i).get("answerer")
    active = await agents_svc.active_ids(s, i.workspace_id)
    subject = f"import:{channel.get('id')}:{msg.get('ts')}"[:200]
    result = await threads_svc.post_message(
        s,
        owner_in(i.workspace_id),
        body_md,
        title=f"From Slack: {common.first_line(text, 60)}",
        mentions=[answerer] if answerer in active else [],
        idempotency_key=f"{i.id}:{subject}",
    )
    if not result.duplicate:
        s.add(IntegrationThread(integration_id=i.id, subject=subject, thread_id=result.thread_id))
    _record(i, "a message sent to Backbone")
    url = console_url(hub, f"/#/threads/{result.thread_id}")
    who_next = f" @{answerer} is on it." if answerer in active else ""
    reply(f"Sent to Backbone: <{url}|open the thread>.{who_next}")


# ---- buttons ---------------------------------------------------------------------------------------------


async def _on_action(
    hub: Hub, s: AsyncSession, i: Integration, slack: Slack, body: dict[str, Any], effects: list[Effect]
) -> None:
    user = (body.get("user") or {}).get("id") or ""
    actions = body.get("actions") or [{}]
    action, value = actions[0].get("action_id") or "", str(actions[0].get("value") or "")
    response_url = body.get("response_url") or ""

    def answer(text: str, replace: bool = True) -> None:
        payload = {"replace_original": replace, "text": text}
        if not replace:
            payload["response_type"] = "ephemeral"
        effects.append(lambda: respond(hub, response_url, payload))

    if action == "open":
        return  # a link button; Slack opens the URL itself
    if user != common.opts(i).get("owner"):
        answer("Only the owner can do that.", replace=False)
        return
    try:
        if action == "approve":
            task = await tasks_svc.get_task_row(s, i.workspace_id, int(value))
            if task.required_output and not task.output:
                answer(
                    f"#{task.id} needs its output before it can be done. Open it in Backbone to add one.", replace=False
                )
                return
            await tasks_svc.update_task(
                s,
                owner_in(i.workspace_id),
                task.id,
                status="done",
                output=task.output or "Approved",
                note="Approved from Slack",
            )
            answer(f"✅ Approved #{task.id}: {common.slack_escape(task.title)}")
        elif action == "send_back":
            task = await tasks_svc.get_task_row(s, i.workspace_id, int(value))
            view = _send_back_view(task, response_url)
            trigger = body.get("trigger_id")
            effects.append(lambda: slack.call("views.open", trigger_id=trigger, view=view))
        elif action in {"outbox_send", "outbox_discard"}:
            from backbone.services import outbox as outbox_svc

            item = await outbox_svc.get(s, i.workspace_id, int(value))
            if action == "outbox_discard":
                await outbox_svc.discard(s, item)
                answer("Discarded. Nothing was posted.")
            else:
                item_id = item.id

                async def send() -> None:
                    try:
                        ok, detail = await hub.relay.send_held(item_id)
                    except HubError as e:
                        ok, detail = False, e.message
                    await respond(
                        hub,
                        response_url,
                        {"replace_original": True, "text": "✅ Sent." if ok else f"Couldn't send: {detail}"},
                    )

                effects.append(send)
    except (HubError, ValueError) as e:
        answer(f"Couldn't do that: {e}", replace=False)


def _send_back_view(task: Task, response_url: str) -> dict[str, Any]:
    return {
        "type": "modal",
        "callback_id": "send_back",
        "private_metadata": json.dumps({"task": task.id, "response_url": response_url}),
        "title": {"type": "plain_text", "text": "Send back"},
        "submit": {"type": "plain_text", "text": "Send back"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            {"type": "section", "text": {"type": "mrkdwn", "text": f"*#{task.id}* {common.slack_escape(task.title)}"}},
            {
                "type": "input",
                "block_id": "note",
                "label": {"type": "plain_text", "text": "What should change?"},
                "element": {"type": "plain_text_input", "action_id": "note", "multiline": True, "max_length": 2000},
            },
        ],
    }


async def _on_view(hub: Hub, s: AsyncSession, i: Integration, body: dict[str, Any], effects: list[Effect]) -> Response:
    view = body.get("view") or {}
    user = (body.get("user") or {}).get("id") or ""
    if view.get("callback_id") != "send_back" or user != common.opts(i).get("owner"):
        return JSONResponse({})
    try:
        meta = json.loads(view.get("private_metadata") or "{}")
        note = view["state"]["values"]["note"]["note"]["value"].strip()
    except (ValueError, KeyError, AttributeError):
        return JSONResponse({})

    def error(text: str) -> Response:
        return JSONResponse({"response_action": "errors", "errors": {"note": text[:150]}})

    try:
        detail = await tasks_svc.get_task(s, i.workspace_id, int(meta.get("task")))
        handoffs = [e for e in detail.history if e.type == "handoff" and e.to_value == OWNER_ID]
        to = (handoffs[-1].from_value if handoffs else None) or (
            detail.created_by if detail.created_by != OWNER_ID else None
        )
        if not to:
            return error("Nobody to send it back to. Open it in Backbone.")
        await tasks_svc.handoff_task(s, owner_in(i.workspace_id), detail.id, to, note, status="todo")
    except (HubError, ValueError, TypeError) as e:
        return error(str(e))
    response_url, done = meta.get("response_url") or "", f"↩️ Sent #{detail.id} back to @{to}."
    effects.append(lambda: respond(hub, response_url, {"replace_original": True, "text": done}))
    return JSONResponse({})


# ---- messages out ----------------------------------------------------------------------------------------


def decision_blocks(text: str, url: str, task: Task | None) -> list[dict[str, Any]]:
    buttons: list[dict[str, Any]] = []
    if task is not None and task.owner_id == OWNER_ID and task.status == "review":
        buttons += [
            {
                "type": "button",
                "action_id": "approve",
                "text": {"type": "plain_text", "text": "Approve"},
                "style": "primary",
                "value": str(task.id),
            },
            {
                "type": "button",
                "action_id": "send_back",
                "text": {"type": "plain_text", "text": "Send back"},
                "value": str(task.id),
            },
        ]
    buttons.append(
        {"type": "button", "action_id": "open", "text": {"type": "plain_text", "text": "Open in Backbone"}, "url": url}
    )
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": common.clip(text, 2900)}},
        {"type": "actions", "elements": buttons},
    ]


def held_blocks(item_id: int, text: str) -> list[dict[str, Any]]:
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": common.clip(text, 2900)}},
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "action_id": "outbox_send",
                    "text": {"type": "plain_text", "text": "Send"},
                    "style": "primary",
                    "value": str(item_id),
                },
                {
                    "type": "button",
                    "action_id": "outbox_discard",
                    "text": {"type": "plain_text", "text": "Discard"},
                    "value": str(item_id),
                },
            ],
        },
    ]


async def check_token(hub: Hub, token: str) -> dict[str, Any]:
    """auth.test: proves the token works and says which workspace and bot user it is."""
    data = await Slack(hub, token).call("auth.test")
    return {"team_id": data.get("team_id"), "team": data.get("team"), "bot_user": data.get("user_id")}


async def owner_dm(hub: Hub, slack: Slack, integration_id: str) -> str | None:
    """The owner's DM channel with the bot: saved when they link, or opened (outside any transaction)."""
    async with hub.db.session() as s:
        i = await s.get(Integration, integration_id)
        o = common.opts(i) if i is not None else {}
    if not o.get("owner"):
        return None
    if o.get("dm"):
        return str(o["dm"])
    channel = ((await slack.call("conversations.open", users=o["owner"])).get("channel") or {}).get("id")
    if channel:
        async with hub.db.session() as s:
            i = await s.get(Integration, integration_id)
            if i is not None:
                i.settings = {**common.opts(i), "dm": channel}
    return channel


async def task_of(s: AsyncSession, ws: str, task_id: int | None) -> Task | None:
    if not task_id:
        return None
    task = await s.get(Task, task_id)
    return task if task is not None and task.workspace_id == ws else None


async def subjects(s: AsyncSession, integration_id: str, thread_id: int) -> list[str]:
    q = select(IntegrationThread.subject).where(
        IntegrationThread.integration_id == integration_id, IntegrationThread.thread_id == thread_id
    )
    return list((await s.execute(q)).scalars())
