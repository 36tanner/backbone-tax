"""Authentication.

- Agents send `Authorization: Bearer bb_...` (one token per agent; the token is the identity), or an
  OAuth access token `bbo_...` from signing in through an app (see backbone.oauth).
- The owner uses the admin token, as a bearer token or through a console session cookie.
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

from starlette.types import ASGIApp, Receive, Scope, Send

from backbone.schemas import DEFAULT_WORKSPACE, OWNER_ID, Actor
from backbone.services import agents as agents_svc
from backbone.services import oauth as oauth_svc

if TYPE_CHECKING:
    from backbone.hub import Hub

log = logging.getLogger(__name__)

SESSION_COOKIE = "backbone_session"
CSRF_HEADER = b"x-requested-with"
CSRF_VALUE = b"backbone"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
PUBLIC_PATHS = {"/api/v1/session", "/api/v1/health"}
TOKEN_CACHE_SECONDS = 10.0

# The admin token is the owner of the default workspace. Public multi-user sign-in (accounts that own
# their own workspaces) slots in here: resolve the session to (workspace, owner) instead of this constant.
OWNER_ACTOR = Actor(workspace_id=DEFAULT_WORKSPACE, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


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

    async def _actor_for_token(self, token: str) -> Actor | None:
        if agents_svc.tokens_equal(token, self.hub.settings.effective_admin_token):
            return OWNER_ACTOR
        key = agents_svc.hash_token(token)
        hit = self._cache.get(key)
        now = time.monotonic()
        if hit and hit[1] > now:
            return hit[0]
        async with self.hub.db.session() as s:
            if token.startswith(oauth_svc.ACCESS_PREFIX):
                actor = await oauth_svc.actor_for_access_token(s, token)
            else:
                agent = await agents_svc.authenticate(s, token)
                actor = agents_svc.actor_of(agent) if agent else None
        if actor:
            self._cache[key] = (actor, now + TOKEN_CACHE_SECONDS)
        else:
            self._cache.pop(key, None)
        return actor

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

        actor: Actor | None = None
        token = _bearer(scope)
        if token:
            actor = await self._actor_for_token(token)
            if actor is None:
                challenge = self._challenge(scope, "invalid_token") if is_mcp else 'Bearer realm="backbone"'
                await _reject(send, 401, "Invalid, expired or revoked token.", challenge)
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

        scope.setdefault("state", {})["actor"] = actor
        if actor.id != OWNER_ID:
            await self.hub.touch(actor)
        await self.app(scope, receive, send)
