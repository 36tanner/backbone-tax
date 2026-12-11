"""Microsoft Teams and Outlook, without registering an app in your company's Entra ID.

In (Teams): an outgoing webhook, which any team member allowed to add apps can create (Team → Manage team
→ Apps → Create an outgoing webhook). Teams POSTs each @mention of it here, signed with
Authorization: HMAC <base64 HMAC-SHA256(base64-decoded security token, body)>, and shows our reply,
which must come within a few seconds, in the thread.

Out (Teams and Outlook): a Workflows webhook ("When a Teams webhook request is received"), Teams'
replacement for the retired incoming webhooks. The flow decides where things go: a channel, a chat with
yourself, or an email to you. Each POST carries an Adaptive Card in `attachments` (what the stock
"post to a channel" template expects) plus plain fields (subject, text, html, link, kind, thread) a custom
flow can use, such as Send an email (V2) with triggerBody()?['subject'] and triggerBody()?['html'].
Workflows can't take button presses back, so approvals open Backbone.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import html
import json
import logging
import re
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.responses import JSONResponse, Response

from backbone.chat import common
from backbone.db.models import Integration, IntegrationThread, utcnow
from backbone.net import check_public_url
from backbone.services import agents as agents_svc
from backbone.services import threads as threads_svc
from backbone.services.answers import owner_in
from backbone.services.errors import Invalid, NotFound

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger("backbone.teams")

LOCAL = {"localhost", "127.0.0.1", "::1"}


def verified(token: str, headers: dict[str, str], raw: bytes) -> bool:
    scheme, _, sig = headers.get("authorization", "").partition(" ")
    if scheme != "HMAC" or not sig:
        return False
    try:
        key = base64.b64decode(token, validate=True)
    except (binascii.Error, ValueError):
        return False
    expected = base64.b64encode(hmac.new(key, raw, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected, sig.strip())


async def check_workflow_url(hub: Hub, ws: str, url: str) -> str:
    """A Workflows webhook URL: https on the public internet (plain http to this machine only while testing
    a personal server). It carries its own signature in the query string, so it's kept in the vault."""
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme == "http" and parts.hostname in LOCAL and not hub.hosted(ws):
        return url
    await check_public_url(url, "The workflow URL")
    return url


def _clean(text: str, webhook_name: str | None) -> str:
    """Teams sends HTML with <at>Name</at> for mentions. Drop our own, keep the rest as @Name, lose tags."""
    if webhook_name:
        text = re.sub(rf"<at>\s*{re.escape(webhook_name)}\s*</at>", "", text, flags=re.IGNORECASE)
    text = re.sub(r"<at>(.*?)</at>", r"@\1", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<br\s*/?>|</p>|</div>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).replace("\xa0", " ").strip()


def _reply(text: str) -> JSONResponse:
    return JSONResponse({"type": "message", "text": text})


async def handle(hub: Hub, integration_id: str, headers: dict[str, str], raw: bytes) -> Response:
    key = hub.settings.effective_secret_key
    async with hub.db.session() as s:
        i = await s.get(Integration, integration_id)
        vault = common.read_vault(key, i) if i else {}
        if (
            i is None
            or i.kind != "teams"
            or not vault.get("hmac_secret")
            or not verified(vault["hmac_secret"], headers, raw)
        ):
            return JSONResponse({"detail": "Unknown hook or bad signature."}, status_code=401)
        try:
            activity = json.loads(raw)
        except ValueError:
            return _reply("That didn't look like a Teams message.")
        if not isinstance(activity, dict) or activity.get("type") != "message":
            return _reply("")
        reply = await _on_message(hub, s, i, activity)
    return _reply(reply)


async def _on_message(hub: Hub, s: AsyncSession, i: Integration, activity: dict[str, Any]) -> str:
    frm = activity.get("from") or {}
    who = common.sender(i, frm.get("aadObjectId") or "", frm.get("name") or "")
    mentions = [e for e in activity.get("entities") or [] if e.get("type") == "mention"]
    webhook_name = next(
        (
            re.sub(r"</?at>", "", e.get("text") or "")
            for e in mentions
            if (e.get("mentioned") or {}).get("id", "").startswith("28:")
        ),
        None,
    ) or common.opts(i).get("webhook_name")
    raw_html = str(activity.get("text") or "")
    if not webhook_name:  # Teams only calls an outgoing webhook when it's @mentioned, almost always first
        first = re.match(r"\s*(?:<p>|<div>)?\s*<at>(.*?)</at>", raw_html, re.IGNORECASE | re.DOTALL)
        webhook_name = first.group(1).strip() if first else None
    text = _clean(raw_html, webhook_name)

    link = common.LINK_MESSAGE.match(text)
    if link:
        if not hub.chat_link_limit.allow(i.id):
            return "Too many tries. Wait a while and get a new code in Backbone."
        if who.id and common.take_link_code(hub.settings.effective_secret_key, i, link.group(1)):
            i.settings = {**common.opts(i), "owner": who.id, "owner_name": who.name, "webhook_name": webhook_name}
            _record(i, f"linked {who.name} as the owner")
            return "Linked: you're the owner. Requests from you wake your agents."
        return "That code didn't match or has expired. Get a new one in Backbone."

    conversation = str((activity.get("conversation") or {}).get("id") or "")
    if not conversation or not text:
        return "Say what you need after the mention."
    subject = f"teams:{conversation}"[:200]
    thread_id = await _thread_for(s, i, subject)
    if thread_id is None and not who.allowed:
        _record(i, f"ignored a mention from {who.name} (not allowed)")
        return "Backbone only takes requests from people its owner has allowed."

    addressed = await common.addressed(s, i, text, who)
    if who.owner:
        actor, body = owner_in(i.workspace_id), text
    else:
        actor = agents_svc.actor_of(await agents_svc.get_agent(s, i.workspace_id, i.agent_id))
        body = f"**{common.zero_width_handles(who.name)}** (Teams): {common.zero_width_handles(text)}"
    result = await threads_svc.post_message(
        s,
        actor,
        common.clip(body, 8000),
        thread_id=thread_id,
        title=None if thread_id else common.first_line(text, 80),
        mentions=addressed,
        idempotency_key=f"{i.id}:{activity.get('id') or ''}" if activity.get("id") else None,
    )
    if thread_id is None and not result.duplicate:
        s.add(IntegrationThread(integration_id=i.id, subject=subject, thread_id=result.thread_id))
    if webhook_name and common.opts(i).get("webhook_name") != webhook_name:
        i.settings = {**common.opts(i), "webhook_name": webhook_name}
    _record(i, f"message from {who.name}")
    if addressed:
        return f"On it: {', '.join(f'@{a}' for a in addressed)}. Replies come through your Backbone workflow."
    return "Posted in Backbone." if who.allowed else "Noted in the Backbone thread."


def _record(i: Integration, what: str) -> None:
    i.last_event_at = utcnow()
    i.last_event = what[:200]
    i.event_count = (i.event_count or 0) + 1


async def _thread_for(s: AsyncSession, i: Integration, subject: str) -> int | None:
    link = await s.get(IntegrationThread, (i.id, subject))
    if link is None:
        return None
    try:
        await threads_svc.get_thread(s, i.workspace_id, link.thread_id)
    except NotFound:
        await s.delete(link)
        return None
    return link.thread_id


# ---- out ----------------------------------------------------------------------------------------------


def _plain(md: str) -> str:
    md = re.sub(r"\[([^\]]+)\]\((https://[^)\s]+)\)", r"\1 (\2)", md)
    return md.replace("**", "")


def _html(md: str) -> str:
    out = html.escape(md)
    out = re.sub(r"\[([^\]]+)\]\((https://[^)\s]+)\)", r'<a href="\2">\1</a>', out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out)
    return out.replace("\n", "<br>")


def card(
    *,
    kind: str,
    title: str,
    text: str,
    link: str,
    thread: dict[str, Any] | None = None,
    facts: list[tuple[str, str]] | None = None,
    reply_to: str | None = None,
) -> dict[str, Any]:
    """One Workflows POST: an Adaptive Card for Teams plus plain fields for flows that send email."""
    body: list[dict[str, Any]] = [
        {"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True},
        {"type": "TextBlock", "text": common.clip(text, 4000), "wrap": True},
    ]
    if facts:
        body.append({"type": "FactSet", "facts": [{"title": k, "value": v} for k, v in facts]})
    content = {
        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": body,
        "actions": [{"type": "Action.OpenUrl", "title": "Open in Backbone", "url": link}],
    }
    plain = _plain(text)
    return {
        "type": "message",
        "attachments": [
            {"contentType": "application/vnd.microsoft.card.adaptive", "contentUrl": None, "content": content}
        ],
        "kind": kind,
        "subject": common.clip(title, 200),
        "text": plain,
        "html": (
            f"<p><b>{html.escape(title)}</b></p><p>{_html(text)}</p>"
            f'<p><a href="{html.escape(link)}">Open in Backbone</a></p>'
        ),
        "link": link,
        "thread": thread,
        "reply_to": reply_to,
    }


async def post_workflow(hub: Hub, ws: str, url: str, payload: dict[str, Any]) -> None:
    await check_workflow_url(hub, ws, url)  # again, right before the request: DNS can change
    try:
        async with httpx2.AsyncClient(timeout=15, follow_redirects=False) as c:
            r = await c.post(url, json=payload)
    except httpx2.HTTPError as e:
        raise Invalid(f"Couldn't reach the workflow ({type(e).__name__}).") from e
    if r.status_code >= 300:
        raise Invalid(f"The workflow answered {r.status_code}.")
