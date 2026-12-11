"""What Slack, Teams and Outlook connections share: the encrypted vault, the one-time code that links your
own account, who may wake agents, and turning Backbone's markdown into something chat apps show well."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, Integration, utcnow
from backbone.services.errors import Invalid

LINK_MINUTES = 15
MAX_ALLOW = 50
HANDLE = re.compile(r"(?<![\w@<|/])@([a-z0-9][a-z0-9_.-]{0,63})", re.IGNORECASE)

# What each kind keeps in its vault, and what a console form may set. Values are never sent back.
VAULT_FIELDS = {
    "slack": ("bot_token", "signing_secret"),
    "teams": ("workflow_url", "hmac_secret"),
    "outlook": ("workflow_url",),
}
# Non-secret settings a console form may change, with their types.
SETTING_FIELDS: dict[str, type] = {
    "answerer": str,
    "allow": list,
    "review": bool,
    "pings": bool,
    "digest_hour": int,
    "tz": str,
}


def _box(server_key: str) -> Fernet:
    key = hashlib.sha256(f"integration-vault\x00{server_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def read_vault(server_key: str, i: Integration) -> dict[str, Any]:
    if not i.vault:
        return {}
    try:
        data = json.loads(_box(server_key).decrypt(i.vault.encode()))
    except (InvalidToken, ValueError):  # the server key changed; the owner pastes the secrets again
        return {}
    return data if isinstance(data, dict) else {}


def write_vault(server_key: str, i: Integration, data: dict[str, Any]) -> None:
    clean = {k: v for k, v in data.items() if v not in (None, "")}
    i.vault = _box(server_key).encrypt(json.dumps(clean).encode()).decode() if clean else None


def vault_status(server_key: str, i: Integration) -> dict[str, bool]:
    """Which secrets are set, for the console. Never the values."""
    data = read_vault(server_key, i)
    return {f: bool(data.get(f)) for f in VAULT_FIELDS.get(i.kind, ())}


def opts(i: Integration) -> dict[str, Any]:
    return dict(i.settings or {})


# ---- linking your own Slack or Microsoft account -----------------------------------------------------


def new_link_code(server_key: str, i: Integration) -> str:
    """A one-time code you send the bot from your own account, which proves that account is you."""
    code = f"{secrets.randbelow(10**4):04d}-{secrets.randbelow(10**4):04d}"
    data = read_vault(server_key, i)
    data["link_code"] = hashlib.sha256(code.replace("-", "").encode()).hexdigest()
    data["link_expires"] = (utcnow() + timedelta(minutes=LINK_MINUTES)).isoformat()
    write_vault(server_key, i, data)
    return code


def take_link_code(server_key: str, i: Integration, code: str) -> bool:
    data = read_vault(server_key, i)
    want, expires = data.get("link_code"), data.get("link_expires")
    if not want or not expires or expires < utcnow().isoformat():
        return False
    got = hashlib.sha256(re.sub(r"\D", "", code).encode()).hexdigest()
    if not hmac.compare_digest(want, got):
        return False
    data.pop("link_code", None)
    data.pop("link_expires", None)
    write_vault(server_key, i, data)
    return True


LINK_MESSAGE = re.compile(r"^\s*link\s+(\d{4}-?\d{4})\s*$", re.IGNORECASE)


# ---- who may wake agents -----------------------------------------------------------------------------


@dataclass
class Sender:
    id: str  # Slack user id or Microsoft (Entra) object id
    name: str
    owner: bool  # the account you linked with a code
    allowed: bool  # you, or on your allowlist: may wake agents


def sender(i: Integration, user_id: str, name: str) -> Sender:
    o = opts(i)
    owner = bool(user_id) and user_id == o.get("owner")
    return Sender(user_id, name or "someone", owner, owner or (bool(user_id) and user_id in (o.get("allow") or [])))


async def addressed(session: AsyncSession, i: Integration, raw_text: str, who: Sender) -> list[str]:
    """Which agents a message wakes: @handles of real agents in the text, or the connection's answerer.
    Nobody, for people who aren't allowed."""
    if not who.allowed:
        return []
    asked = {m.lower() for m in HANDLE.findall(raw_text)}
    rows = await session.execute(
        select(Agent.id).where(Agent.workspace_id == i.workspace_id, Agent.kind == "agent", Agent.is_active.is_(True))
    )
    agents = set(rows.scalars())
    named = sorted(asked & agents)
    if named:
        return named
    answerer = opts(i).get("answerer")
    return [answerer] if answerer in agents else []


async def clean_settings(session: AsyncSession, i: Integration, updates: dict[str, Any]) -> dict[str, Any]:
    """Validate a console form's settings for a chat connection."""
    out = opts(i)
    for key, value in updates.items():
        if key not in SETTING_FIELDS:
            raise Invalid(f"Unknown setting '{key}'.")
        if value is None:
            out.pop(key, None)
            continue
        if key == "answerer":
            value = str(value).strip().lstrip("@").lower()
            if value:
                agent = await session.get(Agent, (i.workspace_id, value))
                if agent is None or agent.kind != "agent" or not agent.is_active:
                    raise Invalid(f"No agent '{value}' in this mode.")
            else:
                out.pop(key, None)
                continue
        elif key == "allow":
            if not isinstance(value, list):
                raise Invalid("allow is a list of ids.")
            ids = sorted({str(v).strip() for v in value if str(v).strip()})
            if len(ids) > MAX_ALLOW or any(not re.fullmatch(r"[A-Za-z0-9:_.-]{2,80}", v) for v in ids):
                raise Invalid("Allowed people are Slack member ids (U0123ABC) or Microsoft object ids, up to 50.")
            value = ids
        elif key == "digest_hour":
            value = int(value)
            if not 0 <= value <= 23:
                raise Invalid("digest_hour is 0 to 23.")
        elif key == "tz":
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

            try:
                ZoneInfo(str(value))
            except (ZoneInfoNotFoundError, ValueError) as e:
                raise Invalid(f"Unknown time zone '{value}'.") from e
        else:
            value = SETTING_FIELDS[key](value)
        out[key] = value
    return out


# ---- text -------------------------------------------------------------------------------------------


def clip(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def first_line(text: str, n: int = 80) -> str:
    line = next((ln.strip(" #>*-") for ln in text.splitlines() if ln.strip(" #>*-")), "")
    return clip(line, n) or "Message"


def slack_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_LINK = re.compile(r"\[([^\]\n]{1,200})\]\((https://[^)\s]{1,800})\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)


def to_mrkdwn(md: str) -> str:
    """Backbone markdown to Slack's mrkdwn. Everything is escaped first, so an agent can't smuggle
    <!channel> or <@U123> pings into Slack; only links we build ourselves survive as <url|label>."""
    s = slack_escape(md)
    s = _LINK.sub(lambda m: f"<{m.group(2)}|{m.group(1).replace('|', '¦')}>", s)
    s = _HEADING.sub(r"*\1*", s)
    return _BOLD.sub(r"*\1*", s)


def zero_width_handles(text: str) -> str:
    return text.replace("@", "@​")
