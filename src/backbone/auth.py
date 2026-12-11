"""Authentication.

- Agents send `Authorization: Bearer bb_...` (one token per agent; the token is the identity), or an
  OAuth access token `bbo_...` from signing in through an app (see backbone.oauth).
- The owner uses the admin token, as a bearer token or through a console session cookie. The owner
  works in one mode (workspace) per request, chosen with the X-Backbone-Workspace header or a
  ?ws= query parameter (for EventSource, which can't set headers). Agents are bound to theirs.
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
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING
from urllib.parse import parse_qs

from starlette.types import ASGIApp, Receive, Scope, Send

from backbone.db.models import Agent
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
PUBLIC_PATHS = {"/api/v1/session", "/api/v1/health"}
TOKEN_CACHE_SECONDS = 10.0

# The admin token is the owner of the default workspace. Public multi-user sign-in (accounts that own
# their own workspaces) slots in here: resolve the session to (workspace, owner) instead of this constant.
OWNER_ACTOR = Actor(workspace_id=DEFAULT_WORKSPACE, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


def owner_in(ws: str) -> Actor:
    return Actor(workspace_id=ws, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


def _requested_workspace(scope: Scope) -> str:
    raw = _header(scope, WORKSPACE_HEADER)
    if raw:
        return raw.decode("latin-1").strip().lower()
    values = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("ws")
    return values[0].strip().lower() if values else DEFAULT_WORKSPACE


class SessionSigner:
    def __init__(self, secret_key: str, admin_token: str) -> None:
        # Binding the admin token into the key means rotating it signs every console session out.
        self._key = hashlib.sha256(f"{secret_key}\x00{admin_token}".encode()).digest()

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, days: int) -> str:
        payload = f"v1.{int(time.time()) + days * 86400}"
        return f"{payload}.{self._sign(payload)}"

    def verify(self, value: str | None) -> bool:
        if not value or value.count(".") != 2:
            return False
        version, exp, sig = value.split(".")
        payload = f"{version}.{exp}"
        if version != "v1" or not exp.isdigit() or not hmac.compare_digest(sig, self._sign(payload)):
            return False
        return int(exp) > time.time()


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


class AuthMiddleware:
    """Resolves the caller on /mcp and /api/*; stores it at scope['state']['actor']."""

    def __init__(self, app: ASGIApp, hub: Hub) -> None:
        self.app = app
        self.hub = hub
        self.signer = SessionSigner(hub.settings.effective_secret_key, hub.settings.effective_admin_token)
        self._cache = hub.token_cache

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
        elif is_api and self.signer.verify(_cookie(scope, SESSION_COOKIE)):
            if scope["method"] not in SAFE_METHODS and _header(scope, CSRF_HEADER) != CSRF_VALUE:
                await _reject(send, 403, "Missing X-Requested-With: backbone header.")
                return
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

        if actor.is_admin:
            ws = _requested_workspace(scope)
            if ws not in self.hub.workspace_ids:
                await _reject(send, 404, f"No mode '{ws}'.")
                return
            actor = owner_in(ws)
        scope.setdefault("state", {})["actor"] = actor
        if actor.id != OWNER_ID:
            await self.hub.touch(actor)
        await self.app(scope, receive, send)
