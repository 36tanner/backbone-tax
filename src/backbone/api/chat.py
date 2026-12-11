"""Slack, Teams and Outlook from the console: save their secrets, link your own account, send a test, and
decide on agents' posts held for approval (the outbox). Owner only."""

from __future__ import annotations

import base64
import binascii
import re

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from backbone.api.routes import hub_of, require_admin
from backbone.chat import CHAT_KINDS, common
from backbone.chat import slack as slack_chat
from backbone.chat import teams as teams_chat
from backbone.db.models import Integration
from backbone.schemas import IntegrationOut
from backbone.services import integrations as svc
from backbone.services import outbox as outbox_svc
from backbone.services.errors import Invalid

router = APIRouter(prefix="/api/v1")


class VaultIn(BaseModel):
    """Secrets to save. Leave a field out (or null) to keep what's there; send "" to clear it."""

    bot_token: str | None = Field(default=None, description="Slack: the Bot User OAuth Token (xoxb-...).")
    signing_secret: str | None = Field(default=None, description="Slack: Basic Information > Signing Secret.")
    workflow_url: str | None = Field(default=None, description="Teams or Outlook: the Workflows webhook URL.")
    hmac_secret: str | None = Field(default=None, description="Teams: the outgoing webhook's security token.")


class SettingsIn(BaseModel):
    answerer: str | None = Field(default=None, description="Agent that answers when nobody is @mentioned.")
    allow: list[str] | None = Field(default=None, description="Other people who may wake agents: member ids.")
    review: bool | None = Field(default=None, description="Hold agents' posts until you send them.")
    pings: bool | None = Field(default=None, description="Ping you here when an agent needs you.")
    digest_hour: int | None = Field(default=None, description="Local hour for a daily digest; null for none.")
    tz: str | None = None


class OutboxSend(BaseModel):
    text: str | None = Field(default=None, max_length=20000, description="Edited text; leave out to send as is.")


def _out(request: Request, i: Integration) -> IntegrationOut:
    hub = hub_of(request)
    base = hub.settings.public_base(request.url.scheme, request.headers.get("host"))
    return svc.integration_out(i, base=base, server_key=hub.settings.effective_secret_key)


async def _chat(request: Request, integration_id: str) -> tuple[str, str]:
    """The connection's kind and mode, checked in a short read."""
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        i = await svc.get(s, actor.workspace_id, integration_id)
        if i.kind not in CHAT_KINDS:
            raise Invalid("That isn't a Slack, Teams or Outlook connection.")
        return i.kind, i.workspace_id


@router.put("/integrations/{integration_id}/vault")
async def save_secrets(integration_id: str, body: VaultIn, request: Request) -> IntegrationOut:
    """Check and save a connection's secrets. Values are encrypted and never sent back."""
    hub = hub_of(request)
    kind, ws = await _chat(request, integration_id)
    given = body.model_dump(exclude_none=True)
    allowed = set(common.VAULT_FIELDS[kind])
    extra = set(given) - allowed
    if extra:
        raise Invalid(f"{', '.join(sorted(extra))} isn't used by {kind}.")
    given = {k: v.strip() for k, v in given.items()}
    team: dict[str, str | None] | None = None
    # Network checks first, outside any transaction.
    if given.get("bot_token"):
        if not given["bot_token"].startswith("xoxb-"):
            raise Invalid("That isn't a bot token: it starts with xoxb-.")
        team = await slack_chat.check_token(hub, given["bot_token"])
    if given.get("signing_secret") and not re.fullmatch(r"[0-9a-f]{16,128}", given["signing_secret"]):
        raise Invalid("The signing secret is a long hex string from the app's Basic Information page.")
    if given.get("workflow_url"):
        given["workflow_url"] = await teams_chat.check_workflow_url(hub, ws, given["workflow_url"])
    if given.get("hmac_secret"):
        try:
            base64.b64decode(given["hmac_secret"], validate=True)
        except (binascii.Error, ValueError) as e:
            raise Invalid("The security token Teams showed is base64; paste it exactly.") from e
    key = hub.settings.effective_secret_key
    async with hub.db.session() as s:
        i = await svc.get(s, ws, integration_id)
        vault = common.read_vault(key, i)
        vault.update(given)
        common.write_vault(key, i, vault)
        if team is not None:
            o = common.opts(i)
            if o.get("team_id") and o["team_id"] != team["team_id"]:
                # A different Slack workspace: the linked account and DM belonged to the old one.
                for stale in ("owner", "owner_name", "dm", "allow"):
                    o.pop(stale, None)
            i.settings = {**o, **team}
        return _out(request, i)


@router.patch("/integrations/{integration_id}/chat")
async def chat_settings(integration_id: str, body: SettingsIn, request: Request) -> IntegrationOut:
    """Who answers, who else may wake agents, approval, pings and the daily digest."""
    _, ws = await _chat(request, integration_id)
    updates = body.model_dump(exclude_unset=True)
    async with hub_of(request).db.session() as s:
        i = await svc.get(s, ws, integration_id)
        i.settings = await common.clean_settings(s, i, updates)
        return _out(request, i)


@router.post("/integrations/{integration_id}/link")
async def link_code(integration_id: str, request: Request) -> dict[str, str | int]:
    """A one-time code to send the bot from your own account, so it knows that account is you."""
    hub = hub_of(request)
    kind, ws = await _chat(request, integration_id)
    if kind == "outlook":
        raise Invalid("Outlook only sends to you, so there's nothing to link.")
    async with hub.db.session() as s:
        i = await svc.get(s, ws, integration_id)
        code = common.new_link_code(hub.settings.effective_secret_key, i)
    hub.chat_link_limit.reset(integration_id)
    how = f"DM the Backbone app in Slack: link {code}" if kind == "slack" else f"In Teams: @Backbone link {code}"
    return {"code": code, "minutes": common.LINK_MINUTES, "how": how}


@router.delete("/integrations/{integration_id}/link")
async def unlink(integration_id: str, request: Request) -> IntegrationOut:
    """Forget the linked account. Nobody can approve or reach agents from chat until you link again."""
    _, ws = await _chat(request, integration_id)
    async with hub_of(request).db.session() as s:
        i = await svc.get(s, ws, integration_id)
        i.settings = {k: v for k, v in common.opts(i).items() if k not in {"owner", "owner_name", "dm"}}
        return _out(request, i)


@router.post("/integrations/{integration_id}/test")
async def send_test(integration_id: str, request: Request) -> dict[str, bool]:
    await _chat(request, integration_id)
    await hub_of(request).relay.test(integration_id)
    return {"ok": True}


# ---- outbox --------------------------------------------------------------------------------------------


@router.get("/outbox")
async def list_outbox(
    request: Request,
    status: str = Query("open", description="open (pending, sending, failed), or one status, or empty for all."),
    limit: int = Query(50, ge=1, le=200),
) -> dict[str, list[dict[str, object]]]:
    actor = require_admin(request)
    if status and status != "open" and status not in outbox_svc.STATUSES:
        raise Invalid(f"status is open or one of {', '.join(outbox_svc.STATUSES)}.")
    async with hub_of(request).db.session() as s:
        return {"items": await outbox_svc.list_items(s, actor.workspace_id, status or None, limit)}


@router.post("/outbox/{item_id}/send")
async def send_outbox(item_id: int, body: OutboxSend, request: Request) -> dict[str, object]:
    """Send an agent's held post, as is or edited."""
    actor = require_admin(request)
    hub = hub_of(request)
    async with hub.db.session() as s:
        await outbox_svc.get(s, actor.workspace_id, item_id)
    ok, detail = await hub.relay.send_held(item_id, body.text)
    return {"ok": ok, "detail": detail}


@router.post("/outbox/{item_id}/discard")
async def discard_outbox(item_id: int, request: Request) -> dict[str, bool]:
    actor = require_admin(request)
    async with hub_of(request).db.session() as s:
        item = await outbox_svc.get(s, actor.workspace_id, item_id)
        await outbox_svc.discard(s, item)
    return {"ok": True}
