"""Authentication.

- Agents send `Authorization: Bearer bb_...` (one token per agent; the token is the identity), or an
  OAuth access token `bbo_...` from signing in through an app (see backbone.oauth).
- The owner uses the admin token, as a bearer token or through a console session cookie. The owner
  works in one mode (workspace) per request, chosen with the X-Backbone-Workspace header or a
  ?ws= query parameter (for EventSource, which can't set headers). Agents are bound to theirs.
- On a server with accounts (backbone.services.accounts), an account signs in with email and password
  and gets a console session of its own. It is the owner of its own modes and nobody else's: a mode
  that belongs to anyone else answers 404, the same as one that doesn't exist. The admin token is the
  owner of the server's own modes only.
- Paused agents, app links and modes get 403 "paused by the owner" (never 401, so apps keep their
  sign-in and pick up where they left off once the owner resumes).
- Wake tokens `bbw_...` are short-lived, signed credentials handed to a webhook or command when an agent
  is woken (see backbone.services.wake); they act as that agent until they expire.
- Cookie-authenticated writes must carry `X-Requested-With: backbone` (a CSRF guard: browsers
  can't add custom headers to cross-site requests without a CORS preflight, which we never allow).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from dataclasses import dataclass
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Receive, Scope, Send

from backbone.db.models import Agent, User
from backbone.limits import Limiter
from backbone.schemas import DEFAULT_WORKSPACE, OWNER_ID, Actor
from backbone.services import agents as agents_svc
from backbone.services import oauth as oauth_svc
from backbone.services import wake as wake_svc

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger(__name__)

SESSION_COOKIE = "backbone_session"
CSRF_HEADER = b"x-requested-with"
WORKSPACE_HEADER = b"x-backbone-workspace"
CSRF_VALUE = b"backbone"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_PATHS = {"/api/v1/session", "/api/v1/health", "/api/v1/accounts"}
TOKEN_CACHE_SECONDS = 10.0

# The admin token is the owner of the default workspace (and the server's other modes).
OWNER_ACTOR = Actor(workspace_id=DEFAULT_WORKSPACE, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


def owner_in(ws: str) -> Actor:
    return Actor(workspace_id=ws, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


def _requested_workspace(scope: Scope) -> str | None:
    raw = _header(scope, WORKSPACE_HEADER)
    if raw and raw.strip():
        return raw.decode("latin-1").strip().lower()
    values = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("ws")
    return values[0].strip().lower() if values and values[0].strip() else None


@dataclass(frozen=True)
class Principal:
    """Who is behind an owner request: an account, or the server owner (user_id None)."""

    user_id: str | None = None


SERVER_OWNER = Principal()


def principal_of(scope_state: dict[str, object]) -> Principal:
    found = scope_state.get("principal")
    return found if isinstance(found, Principal) else SERVER_OWNER


@dataclass(frozen=True)
class Session:
    user_id: str | None  # None: the server owner
    epoch: int = 0


class SessionSigner:
    """Console session cookies. v1: the server owner. v2: an account, with its session epoch, so that a
    password change or "sign out everywhere" ends every older session."""

    def __init__(self, secret_key: str, admin_token: str) -> None:
        # Binding the admin token into the key means rotating it signs every owner session out.
        self._key = hashlib.sha256(f"{secret_key}\x00{admin_token}".encode()).digest()
        self._account_key = hashlib.sha256(f"{secret_key}\x00accounts".encode()).digest()

    @staticmethod
    def _sign(key: bytes, payload: str) -> str:
        return hmac.new(key, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, days: int) -> str:
        payload = f"v1.{int(time.time()) + days * 86400}"
        return f"{payload}.{self._sign(self._key, payload)}"

    def issue_account(self, user_id: str, epoch: int, days: int) -> str:
        payload = f"v2.{user_id}.{epoch}.{int(time.time()) + days * 86400}"
        return f"{payload}.{self._sign(self._account_key, payload)}"

    def read(self, value: str | None) -> Session | None:
        if not value:
            return None
        payload, _, sig = value.rpartition(".")
        parts = payload.split(".")
        if parts[0] == "v1" and len(parts) == 2:
            key, exp = self._key, parts[1]
        elif parts[0] == "v2" and len(parts) == 4 and parts[1].isalnum() and parts[2].isdigit():
            key, exp = self._account_key, parts[3]
        else:
            return None
        if not exp.isdigit() or int(exp) <= time.time() or not hmac.compare_digest(sig, self._sign(key, payload)):
            return None
        return Session(None) if parts[0] == "v1" else Session(parts[1], int(parts[2]))

    def verify(self, value: str | None) -> bool:
        """A valid server-owner session."""
        found = self.read(value)
        return found is not None and found.user_id is None


def _header(scope: Scope, name: bytes) -> bytes | None:
    for k, v in scope.get("headers", []):
        if k == name:
            return v
    return None


def _bearer(scope: Scope) -> str | None:
    raw = _header(scope, b"authorization")
    if not raw:
        return None
    value = raw.decode("latin-1").strip()
    if value[:7].lower() == "bearer ":
        return value[7:].strip() or None
    return None


def _cookie(scope: Scope, name: str) -> str | None:
    raw = _header(scope, b"cookie")
    if not raw:
        return None
    jar: SimpleCookie = SimpleCookie()
    try:
        jar.load(raw.decode("latin-1"))
    except Exception:
        return None
    morsel = jar.get(name)
    return morsel.value if morsel else None


async def _reject(send: Send, status: int, detail: str, challenge: str = 'Bearer realm="backbone"') -> None:
    body = json.dumps({"detail": detail}).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"cache-control", b"no-store"),
    ]
    if status == 401:
        headers.append((b"www-authenticate", challenge.encode("latin-1")))
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _reject_busy(send: Send, retry_after: int) -> None:
    body = json.dumps({"detail": "Too many requests for this mode. Slow down and try again shortly."}).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"retry-after", str(retry_after).encode()),
    ]
    await send({"type": "http.response.start", "status": 429, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class AuthMiddleware:
    """Resolves the caller on /mcp and /api/*; stores it at scope['state']['actor']."""

    def __init__(self, app: ASGIApp, hub: Hub) -> None:
        self.app = app
        self.hub = hub
        self.signer = SessionSigner(hub.settings.effective_secret_key, hub.settings.effective_admin_token)
        self._cache = hub.token_cache
        # Requests per minute for each account's mode (the server owner's modes have no limit).
        self.mode_limiter = Limiter(max(1, hub.settings.account_requests_per_minute), 60.0)

    async def _account(self, session: Session) -> bool:
        """Whether an account session is still good: the account exists, isn't disabled, and its
        session epoch hasn't moved on (password changed, signed out everywhere)."""
        assert session.user_id is not None
        now = time.monotonic()
        hit = self.hub.account_cache.get(session.user_id)
        if hit is None or hit[2] <= now:
            async with self.hub.db.session() as s:
                user = await s.get(User, session.user_id)
            expires = now + TOKEN_CACHE_SECONDS
            hit = (user.session_epoch, user.disabled_at is None, expires) if user else (-1, False, expires)
            self.hub.account_cache[session.user_id] = hit
        return hit[1] and hit[0] == session.epoch

    async def _actor_for_token(self, token: str) -> tuple[Actor, str | None] | None:
        """Who the token belongs to, and why they're paused (None when they aren't)."""
        if agents_svc.tokens_equal(token, self.hub.settings.effective_admin_token):
            return OWNER_ACTOR, None
        key = agents_svc.hash_token(token)
        hit = self._cache.get(key)
        now = time.monotonic()
        if hit and hit[2] > now:
            return hit[0], hit[1]
        found: tuple[Actor, str | None] | None = None
        async with self.hub.db.session() as s:
            if token.startswith(oauth_svc.ACCESS_PREFIX):
                found = await oauth_svc.actor_for_access_token(s, token)
            elif token.startswith(wake_svc.TOKEN_PREFIX):
                who = wake_svc.verify_token(self.hub.settings, token)
                agent = await s.get(Agent, who) if who else None
                if agent and agent.kind == "agent":
                    found = agents_svc.actor_of(agent), agents_svc.paused_reason(agent)
            else:
                agent = await agents_svc.authenticate(s, token)
                if agent:
                    found = agents_svc.actor_of(agent), agents_svc.paused_reason(agent)
        if found:
            self._cache[key] = (*found, now + TOKEN_CACHE_SECONDS)
        else:
            self._cache.pop(key, None)
        return found

    def _challenge(self, scope: Scope, error: str | None = None) -> str:
        """For /mcp, point OAuth-capable clients at our metadata so they can start a sign-in."""
        parts = ['Bearer realm="backbone"']
        if error:
            parts.append(f'error="{error}"')
        if self.hub.settings.oauth_enabled:
            host = (_header(scope, b"host") or b"").decode("latin-1")
            base = self.hub.settings.public_base(scope.get("scheme", "http"), host)
            parts.append(f'resource_metadata="{base}/.well-known/oauth-protected-resource/mcp"')
        return ", ".join(parts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        is_mcp = path == "/mcp" or path.startswith("/mcp/")
        is_api = path.startswith("/api/") and path not in PUBLIC_PATHS
        if not (is_mcp or is_api):
            await self.app(scope, receive, send)
            return

        await self.hub.maybe_refresh_workspaces()
        actor: Actor | None = None
        principal = SERVER_OWNER
        token = _bearer(scope)
        if token:
            found = await self._actor_for_token(token)
            if found is None:
                challenge = self._challenge(scope, "invalid_token") if is_mcp else 'Bearer realm="backbone"'
                await _reject(send, 401, "Invalid, expired or revoked token.", challenge)
                return
            actor, paused = found
            if not actor.is_admin and paused is None and actor.workspace_id in self.hub.paused_workspaces:
                paused = "The owner paused this mode. Nothing is lost; ask them to resume it."
            if paused:
                # 403, not 401: the credentials are fine, so an app shouldn't try to sign in again.
                await _reject(send, 403, paused)
                return
        elif is_api and (session := self.signer.read(_cookie(scope, SESSION_COOKIE))):
            if scope["method"] not in SAFE_METHODS and _header(scope, CSRF_HEADER) != CSRF_VALUE:
                await _reject(send, 403, "Missing X-Requested-With: backbone header.")
                return
            if session.user_id is not None:
                if not await self._account(session):
                    await _reject(send, 401, "Not signed in.")
                    return
                principal = Principal(session.user_id)
            actor = OWNER_ACTOR
        if actor is None:
            if is_mcp:
                hint = (
                    "Sign in with OAuth, or send 'Authorization: Bearer <agent token>'. Create a token in the "
                    "console (Crew) or with: backbone agent add <id>"
                )
                await _reject(send, 401, hint, self._challenge(scope))
            else:
                await _reject(send, 401, "Not signed in.")
            return

        state = scope.setdefault("state", {})
        if actor.is_admin:
            ws = _requested_workspace(scope) or self.hub.first_mode(principal.user_id)
            if ws is None or not self.hub.owns(principal.user_id, ws):
                # Someone else's mode looks exactly like one that doesn't exist.
                await _reject(send, 404, f"No mode '{ws}'." if ws else "You don't have a mode yet.")
                return
            actor = owner_in(ws)
            state["principal"] = principal
        if self.hub.hosted(actor.workspace_id) and not self.mode_limiter.allow(actor.workspace_id):
            await _reject_busy(send, self.mode_limiter.retry_after(actor.workspace_id))
            return
        state["actor"] = actor
        if actor.id != OWNER_ID:
            await self.hub.touch(actor)
        await self.app(scope, receive, send)
