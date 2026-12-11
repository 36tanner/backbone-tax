"""Wake-up settings for agents, the log of runs, and the short-lived tokens runs act with.

The owner picks how each agent wakes when it's @mentioned: a signed webhook, a local command, or a
built-in run on the Claude API or an OpenAI-compatible API. backbone.dispatch does the waking; this
module only stores and checks settings and records what happened.

Wake tokens (bbw_...) let a webhook receiver or a command act as the agent for a short while without
Backbone storing or handing out a long-lived token. They are signed with the server key, expire in
minutes, and are refused while the agent or its mode is paused.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.config import Settings
from backbone.db.models import Agent, AgentRun, utcnow
from backbone.net import check_public_url
from backbone.schemas import RunOut, WakeIn, WakeOut
from backbone.services import agents as agents_svc
from backbone.services.accounts import XAI_URL, ProviderKeys, provider_keys
from backbone.services.errors import Invalid
from backbone.services.events import Event, emit

TOKEN_PREFIX = "bbw_"  # noqa: S105 (a prefix, not a secret)
DEFAULT_CLAUDE_MODEL = "claude-opus-5-5"
OLLAMA_URL = "http://localhost:11434/v1"
FIELDS = (
    "method",
    "url",
    "command",
    "provider",
    "base_url",
    "model",
    "effort",
    "instructions",
    "max_turns",
    "hourly_cap",
    "daily_cap",
    "daily_budget_usd",
    "bearer",
)
SECRET_FIELDS = ("bearer",)


def method_of(agent: Agent) -> str:
    cfg = agent.wake or {}
    method = cfg.get("method", "off")
    return "" if method == "off" else method


# ---- keys -----------------------------------------------------------------------------------------
# Which keys a run may spend comes from backbone.services.accounts.provider_keys: the server's for the
# server owner's modes, the account's own for an account's modes.


def provider_endpoint(keys: ProviderKeys, cfg: dict[str, Any]) -> tuple[str, str | None]:
    """Base URL and key for the openai method. A key only ever goes to the URL it was set for; a custom
    endpoint (ollama) gets none, so a wake setting can't send a key somewhere else."""
    provider = cfg.get("provider", "openai")
    if provider == "xai":
        return XAI_URL, keys.xai
    if provider == "ollama":
        return (cfg.get("base_url") or OLLAMA_URL).rstrip("/"), None
    return keys.openai_base_url, keys.openai


def available(settings: Settings, keys: ProviderKeys) -> dict[str, bool]:
    return {
        "commands": settings.wake_commands and not keys.hosted,
        "anthropic": bool(keys.anthropic),
        "openai": bool(keys.openai),
        "xai": bool(keys.xai),
        # An account's mode: keys come from the account, endpoints must be public https URLs.
        "hosted": keys.hosted,
    }


async def check_endpoint(keys: ProviderKeys, cfg: dict[str, Any]) -> None:
    """For an account's mode, the URL a run is about to call must be public (backbone.net)."""
    if not keys.hosted:
        return
    if cfg.get("method") == "webhook":
        await check_public_url(cfg.get("url", ""), "The webhook URL")
    elif cfg.get("method") == "openai" and cfg.get("provider") == "ollama":
        await check_public_url(cfg.get("base_url") or OLLAMA_URL, "The endpoint")


# ---- webhook signing secret and wake tokens ---------------------------------------------------------


def secret_for(settings: Settings, ws: str, agent_id: str, salt: str) -> str:
    digest = hmac.new(
        settings.effective_secret_key.encode(), f"wake:{ws}:{agent_id}:{salt}".encode(), hashlib.sha256
    ).hexdigest()
    return "bbk_" + digest[:40]


def sign_body(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def _token_key(settings: Settings) -> bytes:
    return hashlib.sha256(f"wake-token\x00{settings.effective_secret_key}".encode()).digest()


def issue_token(settings: Settings, ws: str, agent_id: str) -> tuple[str, datetime]:
    exp = int(time.time()) + settings.wake_token_minutes * 60
    raw = json.dumps([ws, agent_id, exp], separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    sig = hmac.new(_token_key(settings), payload.encode(), hashlib.sha256).hexdigest()
    return f"{TOKEN_PREFIX}{payload}.{sig}", datetime.fromtimestamp(exp, UTC)


def verify_token(settings: Settings, token: str) -> tuple[str, str] | None:
    """(workspace, agent id) for a valid, unexpired wake token; None otherwise."""
    if not token.startswith(TOKEN_PREFIX) or token.count(".") != 1:
        return None
    payload, sig = token[len(TOKEN_PREFIX) :].split(".")
    expected = hmac.new(_token_key(settings), payload.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    try:
        ws, agent_id, exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (ValueError, TypeError):
        return None
    if not isinstance(exp, int) or exp < time.time():
        return None
    return str(ws), str(agent_id)


# ---- settings -------------------------------------------------------------------------------------


def _check_url(url: str, what: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise Invalid(f"{what} must be an http(s) URL.")
    return url


def _clean(settings: Settings, body: WakeIn, current: dict[str, Any], hosted: bool = False) -> dict[str, Any]:
    defaults = WakeIn().model_dump(include=set(FIELDS))
    cfg = {**defaults, **current, **body.model_dump(include=set(FIELDS), exclude_unset=True)}
    method = cfg["method"]
    cfg["bearer"] = (cfg.get("bearer") or "").strip()
    if method == "webhook":
        cfg["url"] = _check_url(cfg["url"], "The webhook URL")
    elif method == "command":
        if hosted:
            raise Invalid("Command wake-ups run programs on the server, so accounts can't use them. Use a webhook.")
        if not settings.wake_commands:
            raise Invalid(
                "Command wake-ups are off on this server. Start it with BACKBONE_WAKE_COMMANDS=true to allow them."
            )
        cfg["command"] = cfg["command"].strip()
        if not cfg["command"]:
            raise Invalid("Give the command to run.")
    elif method == "claude":
        cfg["model"] = (cfg["model"] or DEFAULT_CLAUDE_MODEL).strip()
        if not cfg["model"].startswith("claude-"):
            raise Invalid("For the Claude method, the model is a Claude model id such as claude-opus-5-5.")
    elif method == "openai":
        cfg["model"] = cfg["model"].strip()
        if not cfg["model"]:
            raise Invalid("Give the model id, for example the one your provider lists for chat completions.")
        if cfg["provider"] == "ollama":
            cfg["base_url"] = _check_url(cfg["base_url"] or OLLAMA_URL, "The endpoint")
    if body.new_secret or not cfg.get("salt"):
        cfg["salt"] = secrets.token_hex(8)
    return cfg


async def _wakeable_agent(session: AsyncSession, ws: str, agent_id: str) -> Agent:
    agent = await agents_svc.get_agent(session, ws, agent_id)
    if agent.kind != "agent":
        raise Invalid(f"@{agent.id} is {'you' if agent.kind == 'human' else 'an integration'}: only agents wake up.")
    return agent


async def get_wake(session: AsyncSession, settings: Settings, ws: str, agent_id: str) -> WakeOut:
    agent = await _wakeable_agent(session, ws, agent_id)
    return await _wake_out(session, settings, agent)


async def set_wake(session: AsyncSession, settings: Settings, ws: str, agent_id: str, body: WakeIn) -> WakeOut:
    agent = await _wakeable_agent(session, ws, agent_id)
    keys = await provider_keys(session, settings, ws)
    cfg = _clean(settings, body, dict(agent.wake or {}), hosted=keys.hosted)
    cfg.pop("cooldown_until", None)  # saving the settings is the owner saying "go again"
    await check_endpoint(keys, cfg)
    agent.wake = cfg
    await session.flush()
    emit(session, Event("agent.updated", ws, {"agent_id": agent.id}))
    return await _wake_out(session, settings, agent)


async def _wake_out(session: AsyncSession, settings: Settings, agent: Agent) -> WakeOut:
    cfg = {k: v for k, v in (agent.wake or {}).items() if k in FIELDS and k not in SECRET_FIELDS}
    salt = (agent.wake or {}).get("salt")
    return WakeOut(
        **cfg,
        agent=agent.id,
        has_bearer=bool((agent.wake or {}).get("bearer")),
        cooldown_until=cooling_until(agent.wake or {}) or "",
        secret=secret_for(settings, agent.workspace_id, agent.id, salt) if salt else "",
        available=available(settings, await provider_keys(session, settings, agent.workspace_id)),
        runs=await list_runs(session, agent.workspace_id, agent.id, limit=10),
    )


# ---- cool-downs ----------------------------------------------------------------------------------
# A runner that says its plan is out of usage (HTTP 429) pauses the agent's wake-ups until it resets,
# so mentions wait in the inbox instead of burning retries.

MAX_COOLDOWN = timedelta(hours=24)


def cooling_until(cfg: dict[str, Any]) -> str | None:
    """The ISO time waking resumes, while a cool-down is on; None otherwise."""
    until = cfg.get("cooldown_until")
    if not until:
        return None
    try:
        when = datetime.fromisoformat(until)
    except ValueError:
        return None
    return until if when > datetime.now(UTC) else None


def start_cooldown(agent: Agent, seconds: int) -> str:
    seconds = max(60, min(int(seconds), int(MAX_COOLDOWN.total_seconds())))
    until = (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(timespec="seconds")
    agent.wake = {**(agent.wake or {}), "cooldown_until": until}
    return until


# ---- runs -----------------------------------------------------------------------------------------


def run_out(r: AgentRun) -> RunOut:
    return RunOut(
        id=r.id,
        agent=r.agent_id,
        method=r.method,
        reason=r.reason,
        thread_ids=list(r.thread_ids or []),
        status=r.status,
        detail=r.detail,
        model=r.model,
        turns=r.turns,
        input_tokens=r.input_tokens,
        output_tokens=r.output_tokens,
        cache_read_tokens=r.cache_read_tokens,
        cache_write_tokens=r.cache_write_tokens,
        created_at=r.created_at,
        finished_at=r.finished_at,
    )


async def list_runs(session: AsyncSession, ws: str, agent_id: str | None = None, limit: int = 50) -> list[RunOut]:
    q = select(AgentRun).where(AgentRun.workspace_id == ws)
    if agent_id:
        q = q.where(AgentRun.agent_id == agent_id)
    rows = (await session.scalars(q.order_by(AgentRun.id.desc()).limit(max(1, min(limit, 200))))).all()
    return [run_out(r) for r in rows]


async def runs_since(session: AsyncSession, ws: str, since: timedelta, agent_id: str | None = None) -> int:
    """Runs that counted against a cap (skipped ones don't) in the last `since`."""
    q = select(func.count(AgentRun.id)).where(
        AgentRun.workspace_id == ws, AgentRun.status != "skipped", AgentRun.created_at >= utcnow() - since
    )
    if agent_id:
        q = q.where(AgentRun.agent_id == agent_id)
    return int(await session.scalar(q) or 0)


def record(session: AsyncSession, run: AgentRun) -> None:
    emit(
        session,
        Event("run.updated", run.workspace_id, {"run_id": run.id, "agent_id": run.agent_id, "status": run.status}),
    )
