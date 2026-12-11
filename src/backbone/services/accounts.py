"""Accounts, for running Backbone as a service.

An account signs in with email and password and owns its own modes. Modes stay air-gapped across
accounts exactly as they are within one: an account's agents, threads, tasks and context are invisible
to every other account and to the server owner's console. The server owner (the admin token) owns the
modes with no owner_user_id.

What changes for an account's modes, because the server acts for someone it doesn't fully trust:
- Wake-ups and auto-answers use the account's own provider keys, never the server's.
- Webhook and model endpoint URLs must be public https URLs (backbone.net); command wake-ups are off.
- Limits on modes, agents per mode and requests per minute (BACKBONE_ACCOUNT_*).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.config import Settings
from backbone.db.models import (
    Agent,
    Base,
    Integration,
    IntegrationThread,
    Invite,
    User,
    Workspace,
    WorkspaceLink,
    utcnow,
)
from backbone.services.agents import ensure_workspace
from backbone.services.errors import Conflict, Forbidden, Invalid, NotFound

PASSWORD_MIN = 10
PASSWORD_MAX = 256
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s.]{2,}$")
# scrypt at 2^15 costs about 32 MiB and a few dozen milliseconds per check.
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2**15, 8, 1
PROVIDERS = ("anthropic", "openai", "xai")
OPENAI_URL = "https://api.openai.com/v1"
XAI_URL = "https://api.x.ai/v1"
INVITE_PREFIX = "bbi_"
# Hashed when an email has no account, so a miss takes as long as a wrong password.
_DUMMY_HASH = ""


# ---- passwords ------------------------------------------------------------------------------------


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=128 * 1024 * 1024, dklen=32)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = _scrypt(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def check_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        got = _scrypt(password, _unb64(salt), int(n), int(r), int(p))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, _unb64(digest))


def check_new_password(password: str) -> str:
    if len(password) < PASSWORD_MIN:
        raise Invalid(f"Use at least {PASSWORD_MIN} characters for the password.")
    if len(password) > PASSWORD_MAX:
        raise Invalid(f"That password is over {PASSWORD_MAX} characters.")
    return password


async def _hash(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


async def _check(password: str, stored: str) -> bool:
    return await asyncio.to_thread(check_password, password, stored)


def normalize_email(email: str) -> str:
    email = (email or "").strip().lower()
    if len(email) > 254 or not EMAIL_RE.match(email):
        raise Invalid("That doesn't look like an email address.")
    return email


# ---- provider keys, encrypted at rest --------------------------------------------------------------


def _box(settings: Settings) -> Fernet:
    key = hashlib.sha256(f"account-keys\x00{settings.effective_secret_key}".encode()).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def read_keys(settings: Settings, user: User) -> dict[str, str]:
    if not user.keys:
        return {}
    try:
        data = json.loads(_box(settings).decrypt(user.keys.encode()))
    except (InvalidToken, ValueError):  # the server key changed: the stored keys can't be read any more
        return {}
    return {k: v for k, v in data.items() if k in PROVIDERS and isinstance(v, str) and v}


def key_status(settings: Settings, user: User) -> dict[str, bool]:
    keys = read_keys(settings, user)
    return {p: p in keys for p in PROVIDERS}


async def set_keys(session: AsyncSession, settings: Settings, user: User, updates: dict[str, str | None]) -> None:
    """Set or clear (None or "") provider keys; providers left out keep theirs."""
    keys = read_keys(settings, user)
    for provider, value in updates.items():
        if provider not in PROVIDERS:
            raise Invalid(f"Unknown provider '{provider}'. Use one of {', '.join(PROVIDERS)}.")
        value = (value or "").strip()
        if len(value) > 512 or any(c.isspace() for c in value):
            raise Invalid(f"That {provider} key doesn't look right.")
        if value:
            keys[provider] = value
        else:
            keys.pop(provider, None)
    user.keys = _box(settings).encrypt(json.dumps(keys).encode()).decode() if keys else None
    await session.flush()


@dataclass(frozen=True)
class ProviderKeys:
    """The keys a mode's wake-ups and auto-answers may spend, and where the OpenAI-style key may go."""

    anthropic: str | None
    openai: str | None
    xai: str | None
    openai_base_url: str
    # The mode belongs to an account: outbound URLs must be public, and no commands run.
    hosted: bool


def server_keys(settings: Settings) -> ProviderKeys:
    return ProviderKeys(
        anthropic=settings.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY") or None,
        openai=settings.openai_api_key or os.environ.get("OPENAI_API_KEY") or None,
        xai=settings.xai_api_key or os.environ.get("XAI_API_KEY") or None,
        openai_base_url=settings.openai_base_url.rstrip("/"),
        hosted=False,
    )


async def provider_keys(session: AsyncSession, settings: Settings, ws: str) -> ProviderKeys:
    """The server's keys for the server owner's modes; the account's own keys for an account's modes."""
    owner = await session.scalar(select(Workspace.owner_user_id).where(Workspace.id == ws))
    if owner is None:
        return server_keys(settings)
    user = await session.get(User, owner)
    keys = read_keys(settings, user) if user else {}
    return ProviderKeys(
        anthropic=keys.get("anthropic"),
        openai=keys.get("openai"),
        xai=keys.get("xai"),
        openai_base_url=OPENAI_URL,
        hosted=True,
    )


# ---- accounts -------------------------------------------------------------------------------------


async def new_mode_id(session: AsyncSession, base: str) -> str:
    """A mode id no one has: account modes share one namespace with everyone else's."""
    base = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:40] or "mode"  # the suffix keeps it 2+ chars
    while True:
        candidate = f"{base}-{secrets.token_hex(3)}"
        if await session.get(Workspace, candidate) is None:
            return candidate


async def create_user(
    session: AsyncSession, email: str, password: str, name: str = "", *, invite: str | None = None
) -> User:
    """A new account with one mode, Personal. With `invite`, the code must be valid for this email."""
    email = normalize_email(email)
    check_new_password(password)
    if await session.scalar(select(User.id).where(User.email == email)):
        raise Conflict("There's already an account for that email. Sign in instead.")
    invite_row = await _valid_invite(session, invite, email) if invite is not None else None
    user = User(
        id=secrets.token_hex(8),
        email=email,
        name=" ".join((name or "").split())[:128] or email.split("@")[0],
        password_hash=await _hash(password),
    )
    session.add(user)
    await session.flush()
    ws = await ensure_workspace(session, await new_mode_id(session, email.split("@")[0][:24]), "Personal")
    ws.owner_user_id = user.id
    ws.kind = "personal"
    if invite_row is not None:
        invite_row.used_at, invite_row.used_by = utcnow(), user.id
    await session.flush()
    return user


async def by_email(session: AsyncSession, email: str) -> User | None:
    try:
        email = normalize_email(email)
    except Invalid:
        return None
    return await session.scalar(select(User).where(User.email == email))


async def authenticate(session: AsyncSession, email: str, password: str) -> User | None:
    """The account, if the password is right. Disabled accounts raise Forbidden (after the check)."""
    global _DUMMY_HASH
    user = await by_email(session, email)
    if user is None:
        if not _DUMMY_HASH:
            _DUMMY_HASH = await _hash(secrets.token_urlsafe(16))
        await _check(password, _DUMMY_HASH)
        return None
    if not await _check(password, user.password_hash):
        return None
    if user.disabled_at is not None:
        raise Forbidden("This account is disabled. Ask whoever runs this server.")
    user.last_sign_in_at = utcnow()
    return user


async def password_ok(user: User, password: str) -> bool:
    return await _check(password, user.password_hash)


async def change_password(session: AsyncSession, user: User, current: str, new: str) -> None:
    if not await _check(current, user.password_hash):
        raise Invalid("The current password isn't right.")
    await set_password(session, user, new)


async def set_password(session: AsyncSession, user: User, new: str) -> None:
    """Set the password and sign every console session out."""
    user.password_hash = await _hash(check_new_password(new))
    user.session_epoch += 1
    await session.flush()


async def sign_out_everywhere(session: AsyncSession, user: User) -> None:
    user.session_epoch += 1
    await session.flush()


async def get_user(session: AsyncSession, user_id: str) -> User:
    user = await session.get(User, user_id)
    if user is None:
        raise NotFound("No such account.")
    return user


async def list_users(session: AsyncSession) -> list[tuple[User, int]]:
    """Every account with its number of modes, newest first."""
    modes = (
        select(Workspace.owner_user_id, func.count().label("n"))
        .where(Workspace.owner_user_id.is_not(None))
        .group_by(Workspace.owner_user_id)
        .subquery()
    )
    q = select(User, func.coalesce(modes.c.n, 0)).outerjoin(modes, modes.c.owner_user_id == User.id)
    rows = (await session.execute(q.order_by(User.created_at.desc()))).all()
    return [(u, int(n)) for u, n in rows]


async def count_users(session: AsyncSession) -> int:
    return int(await session.scalar(select(func.count()).select_from(User)) or 0)


async def set_disabled(session: AsyncSession, user_id: str, disabled: bool) -> User:
    user = await get_user(session, user_id)
    user.disabled_at = (user.disabled_at or utcnow()) if disabled else None
    if disabled:
        user.session_epoch += 1
    await session.flush()
    return user


async def modes_of(session: AsyncSession, user_id: str) -> list[str]:
    q = select(Workspace.id).where(Workspace.owner_user_id == user_id).order_by(Workspace.created_at, Workspace.id)
    return list((await session.execute(q)).scalars())


async def delete_user(session: AsyncSession, user_id: str) -> int:
    """Delete an account and everything in its modes. Returns how many modes went with it."""
    user = await get_user(session, user_id)
    ws_ids = await modes_of(session, user.id)
    if ws_ids:
        integrations = select(Integration.id).where(Integration.workspace_id.in_(ws_ids))
        await session.execute(delete(IntegrationThread).where(IntegrationThread.integration_id.in_(integrations)))
        await session.execute(delete(WorkspaceLink).where(WorkspaceLink.source_id.in_(ws_ids)))
        # Children before parents. Every table with a workspace_id is per-mode data.
        for table in reversed(Base.metadata.sorted_tables):
            if "workspace_id" in table.c:
                await session.execute(delete(table).where(table.c.workspace_id.in_(ws_ids)))
        await session.execute(delete(Workspace).where(Workspace.id.in_(ws_ids)))
    await session.execute(update(Invite).where(Invite.used_by == user.id).values(used_by=None))
    await session.delete(user)
    await session.flush()
    return len(ws_ids)


# ---- limits ---------------------------------------------------------------------------------------


async def owner_of(session: AsyncSession, ws: str) -> str | None:
    return await session.scalar(select(Workspace.owner_user_id).where(Workspace.id == ws))


async def check_agent_quota(session: AsyncSession, settings: Settings, ws: str) -> None:
    """Accounts get at most BACKBONE_ACCOUNT_AGENTS agents per mode; the server owner has no cap."""
    if await owner_of(session, ws) is None:
        return
    n = await session.scalar(
        select(func.count()).select_from(Agent).where(Agent.workspace_id == ws, Agent.kind != "human")
    )
    if (n or 0) >= settings.account_agents:
        raise Invalid(f"That's {settings.account_agents} agents in this mode, the most an account can have.")


# ---- invites --------------------------------------------------------------------------------------


def _invite_hash(code: str) -> str:
    return hashlib.sha256(code.strip().encode()).hexdigest()


async def create_invite(session: AsyncSession, email: str | None = None, days: int = 7) -> str:
    """A one-time sign-up code. Only its hash is stored, so it's shown once."""
    code = INVITE_PREFIX + secrets.token_urlsafe(18)
    session.add(
        Invite(
            code_hash=_invite_hash(code),
            email=normalize_email(email) if email else None,
            expires_at=utcnow() + timedelta(days=max(1, min(days, 90))),
        )
    )
    await session.flush()
    return code


async def _valid_invite(session: AsyncSession, code: str | None, email: str) -> Invite:
    row = await session.get(Invite, _invite_hash(code)) if code else None
    if row is None or row.used_at is not None or row.expires_at < utcnow():
        raise Forbidden("That invite code isn't valid any more. Ask for a new one.")
    if row.email and row.email != email:
        raise Forbidden("That invite is for a different email address.")
    return row
