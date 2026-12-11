"""OAuth 2.1 sign-in, so apps like Claude and ChatGPT connect with a click instead of a pasted token.

Backbone is its own authorization server, and /mcp is the protected resource, per the MCP
authorization spec:

1. An app calls /mcp without a token and gets a 401 whose WWW-Authenticate header points at the
   protected-resource metadata, which names this server as the authorization server.
2. The app registers itself (/register, RFC 7591) and sends the owner's browser to /authorize
   with PKCE.
3. /authorize hands the browser to the console at /#/connect/<ticket>. The owner signs in if
   needed, sees which app is asking and where it will be sent back to, and picks the agent the
   app acts as: an existing one or a new one.
4. Approving issues a one-time code. The app trades it at /token for an access token and a
   refresh token that rotates on every use. Both are stored hashed.

An app gets exactly one agent's identity and nothing more: never the owner's. Disabling the agent
cuts it off within seconds, and the Crew page lists every connected app with a Disconnect button.

The MCP SDK's handlers do the protocol work (request validation, PKCE, client authentication).
This module supplies storage, the consent step and the metadata documents.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response
from mcp.server.auth.handlers.authorize import AuthorizationHandler
from mcp.server.auth.handlers.register import RegistrationHandler
from mcp.server.auth.handlers.revoke import RevocationHandler
from mcp.server.auth.handlers.token import TokenHandler
from mcp.server.auth.middleware.client_auth import ClientAuthenticator
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.server.transport_security import DEFAULT_MAX_REQUEST_BODY_SIZE, RequestBodyLimitMiddleware
from mcp.shared.auth import InvalidRedirectUriError, OAuthClientInformationFull, OAuthToken
from pydantic import AnyUrl, BaseModel, Field
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request as StarletteRequest
from starlette.responses import JSONResponse
from starlette.routing import Route, request_response
from starlette.types import ASGIApp

from backbone.db.models import Agent
from backbone.hub import Hub
from backbone.schemas import OWNER_ID, ConnectionOut
from backbone.services import accounts as accounts_svc
from backbone.services import agents as agents_svc
from backbone.services import oauth as svc
from backbone.services.errors import Forbidden, Invalid, NotFound

TICKET_TTL = 15 * 60
# Schemes a browser must never be sent to, whatever a client registers.
BLOCKED_SCHEMES = {"javascript", "data", "vbscript", "file", "about", "blob"}
LOOPBACK = {"localhost", "127.0.0.1", "::1"}
LOOPBACK_URL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def redirect_uri_problem(uri: str) -> str | None:
    """Why a redirect URI is unacceptable, or None. OAuth 2.1: https, loopback http, or an app's own scheme."""
    parts = urlsplit(uri)
    scheme = parts.scheme.lower()
    if not scheme or scheme in BLOCKED_SCHEMES:
        return f"Redirect URI scheme '{scheme or '(none)'}' is not allowed."
    if parts.fragment:
        return "Redirect URIs can't have a fragment."
    if scheme == "http" and (parts.hostname or "").lower() not in LOOPBACK:
        return "Plain http redirect URIs are only allowed for localhost."
    return None


def suggest_agent_id(client_name: str) -> str:
    """'Claude' -> 'claude', 'Claude Code (backbone)' -> 'claude-code'."""
    base = re.sub(r"\(.*?\)", "", client_name or "").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", base).strip("-")[:64]
    return slug if agents_svc.AGENT_ID_RE.match(slug) and slug not in agents_svc.RESERVED_IDS else "app"


class Tickets:
    """Signed, expiring consent tickets: the /authorize request, carried through the console."""

    def __init__(self, secret_key: str) -> None:
        self._key = hashlib.sha256(f"backbone-oauth-ticket\x00{secret_key}".encode()).digest()

    def _sig(self, payload: str) -> str:
        mac = hmac.new(self._key, payload.encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(mac).decode().rstrip("=")

    def seal(self, data: dict[str, Any]) -> str:
        body = json.dumps({**data, "exp": int(time.time()) + TICKET_TTL}, separators=(",", ":"))
        payload = base64.urlsafe_b64encode(body.encode()).decode().rstrip("=")
        return f"{payload}.{self._sig(payload)}"

    def open(self, ticket: str) -> dict[str, Any] | None:
        if not ticket or len(ticket) > 8192 or ticket.count(".") != 1:
            return None
        payload, sig = ticket.split(".")
        if not hmac.compare_digest(sig, self._sig(payload)):
            return None
        try:
            data = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        except ValueError:
            return None
        if not isinstance(data, dict) or data.get("exp", 0) < time.time():
            return None
        return data


class Client(OAuthClientInformationFull):
    """A registered app, with two leniencies real clients need.

    Scopes mean nothing here (an app reaches exactly what its agent can), so any requested scope is
    accepted rather than failing apps that ask for, say, "openid". And loopback redirect URIs match
    on any port (RFC 8252 7.3), since desktop apps listen wherever a port is free.
    """

    def validate_scope(self, requested_scope: str | None) -> list[str] | None:
        return requested_scope.split() if requested_scope else None

    def validate_redirect_uri(self, redirect_uri: AnyUrl | None) -> AnyUrl:
        try:
            return super().validate_redirect_uri(redirect_uri)
        except InvalidRedirectUriError:
            if (
                redirect_uri is None
                or redirect_uri.scheme != "http"
                or (redirect_uri.host or "") not in LOOPBACK_URL_HOSTS
            ):
                raise
            want = (redirect_uri.host, redirect_uri.path, redirect_uri.query)
            for registered in self.redirect_uris or []:
                if registered.scheme == "http" and (registered.host, registered.path, registered.query) == want:
                    return redirect_uri
            raise


class Code(AuthorizationCode):
    workspace_id: str
    agent_id: str
    code_hash: str


class Refresh(RefreshToken):
    grant_id: int
    refresh_hash: str


class Access(AccessToken):
    grant_id: int


class Provider:
    """The SDK's OAuthAuthorizationServerProvider, backed by the database."""

    def __init__(self, hub: Hub, tickets: Tickets) -> None:
        self.hub = hub
        self.tickets = tickets

    @property
    def access_ttl(self) -> timedelta:
        return timedelta(hours=self.hub.settings.oauth_access_hours)

    @property
    def refresh_ttl(self) -> timedelta:
        return timedelta(days=self.hub.settings.oauth_refresh_days)

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with self.hub.db.session() as s:
            row = await svc.get_client(s, client_id)
            return Client.model_validate(row.info) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            if problem := redirect_uri_problem(str(uri)):
                raise RegistrationError("invalid_redirect_uri", problem)
        first = urlsplit(str((client_info.redirect_uris or [""])[0])).hostname or ""
        name = (client_info.client_name or first or "An app").strip()
        async with self.hub.db.session() as s:
            await svc.save_client(s, client_info.client_id or "", name, client_info.model_dump(mode="json"))

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource:
            parts = urlsplit(params.resource)
            own = (parts.hostname or "").lower() in self.hub.settings.own_hostnames()
            if not own or parts.path.rstrip("/") not in ("", "/mcp"):
                raise AuthorizeError("invalid_target", f"This server doesn't issue tokens for {params.resource}.")
        ticket = self.tickets.seal(
            {
                "c": client.client_id,
                "r": str(params.redirect_uri),
                "x": params.redirect_uri_provided_explicitly,
                "s": params.state,
                "ch": params.code_challenge,
                "sc": params.scopes or [],
                "rs": params.resource,
            }
        )
        # Relative, so the browser stays on whichever host it reached us at (and keeps its session).
        return f"/#/connect/{ticket}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str) -> Code | None:
        async with self.hub.db.session() as s:
            row = await svc.get_code(s, authorization_code)
            if row is None or row.client_id != client.client_id:
                return None
            d = row.data
            return Code(
                code=authorization_code,
                code_hash=row.code_hash,
                client_id=row.client_id,
                scopes=d.get("scopes") or [],
                expires_at=row.expires_at.timestamp(),
                code_challenge=d["code_challenge"],
                redirect_uri=d["redirect_uri"],
                redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
                resource=d.get("resource"),
                subject=f"{row.workspace_id}/{row.agent_id}",
                workspace_id=row.workspace_id,
                agent_id=row.agent_id,
            )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: Code
    ) -> OAuthToken:
        # The SDK's TokenError is a frozen exception, which can't pass through a context manager's
        # exit; so decide inside the session and raise after it closes.
        problem: tuple[str, str] | None = None
        issued = None
        async with self.hub.db.session() as s:
            row = await svc.get_client(s, client.client_id or "")
            if not await svc.consume_code(s, authorization_code.code_hash):
                problem = ("invalid_grant", "authorization code was already used")
            elif not await svc.agent_exists(s, authorization_code.workspace_id, authorization_code.agent_id):
                problem = ("invalid_grant", "that agent is gone")
            elif row is None:
                problem = ("invalid_client", "client registration is gone")
            else:
                issued = await svc.create_grant(
                    s,
                    client=row,
                    ws=authorization_code.workspace_id,
                    agent_id=authorization_code.agent_id,
                    scopes=authorization_code.scopes,
                    resource=authorization_code.resource,
                    access_ttl=self.access_ttl,
                    refresh_ttl=self.refresh_ttl,
                )
        if problem or issued is None:
            raise TokenError(*(problem or ("invalid_grant", "could not issue tokens")))  # type: ignore[arg-type]
        return _token(issued)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> Refresh | None:
        async with self.hub.db.session() as s:
            g = await svc.grant_by_refresh(s, refresh_token)
            if g is None or g.client_id != client.client_id:
                return None
            return Refresh(
                token=refresh_token,
                client_id=g.client_id,
                scopes=list(g.scopes),
                expires_at=int(g.refresh_expires_at.timestamp()),
                resource=g.resource,
                subject=f"{g.workspace_id}/{g.agent_id}",
                grant_id=g.id,
                refresh_hash=g.refresh_hash,
            )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: Refresh, scopes: list[str]
    ) -> OAuthToken:
        # Refreshing works while paused, so resuming needs no new sign-in; the access token it
        # gets is refused (403) until the owner resumes. Cutting access for good is Disconnect.
        issued = None
        async with self.hub.db.session() as s:
            ws, _, agent_id = (refresh_token.subject or "").partition("/")
            exists = await svc.agent_exists(s, ws, agent_id)
            if exists:
                issued = await svc.rotate_grant(
                    s,
                    refresh_token.grant_id,
                    refresh_token.refresh_hash,
                    access_ttl=self.access_ttl,
                    refresh_ttl=self.refresh_ttl,
                )
        if not exists:
            raise TokenError("invalid_grant", "that agent is gone")
        if issued is None:
            raise TokenError("invalid_grant", "refresh token was already used")
        self.hub.token_cache.clear()
        return _token(issued)

    async def load_access_token(self, token: str) -> Access | None:
        async with self.hub.db.session() as s:
            g = await svc.grant_by_access(s, token)
            if g is None:
                return None
            return Access(
                token=token,
                client_id=g.client_id,
                scopes=list(g.scopes),
                expires_at=int(g.access_expires_at.timestamp()),
                resource=g.resource,
                subject=f"{g.workspace_id}/{g.agent_id}",
                grant_id=g.id,
            )

    async def revoke_token(self, token: Access | Refresh) -> None:
        async with self.hub.db.session() as s:
            try:
                await svc.revoke(s, token.grant_id)
            except NotFound:  # already gone: revocation is idempotent
                return
        self.hub.token_cache.clear()


def _token(issued: svc.IssuedTokens) -> OAuthToken:
    return OAuthToken(
        access_token=issued.access_token,
        expires_in=issued.expires_in,
        refresh_token=issued.refresh_token,
        scope=" ".join(issued.scopes) or None,
    )


def _cors(app: ASGIApp, methods: list[str]) -> ASGIApp:
    return CORSMiddleware(app, allow_origins=["*"], allow_methods=methods, allow_headers=["mcp-protocol-version"])


def _limited(app: ASGIApp) -> ASGIApp:
    return RequestBodyLimitMiddleware(app, DEFAULT_MAX_REQUEST_BODY_SIZE)


class OAuth:
    """Wires the provider, the SDK handlers and the metadata documents into routes."""

    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self.tickets = Tickets(hub.settings.effective_secret_key)
        self.provider = Provider(hub, self.tickets)

    def base(self, request: StarletteRequest) -> str:
        return self.hub.settings.public_base(request.url.scheme, request.headers.get("host"))

    async def resource_metadata(self, request: StarletteRequest) -> JSONResponse:
        base = self.base(request)
        return JSONResponse(
            {
                "resource": f"{base}/mcp",
                "authorization_servers": [base],
                "bearer_methods_supported": ["header"],
                "resource_name": "Backbone",
            },
            headers={"Cache-Control": "no-store"},
        )

    async def server_metadata(self, request: StarletteRequest) -> JSONResponse:
        base = self.base(request)
        return JSONResponse(
            {
                "issuer": base,
                "authorization_endpoint": f"{base}/authorize",
                "token_endpoint": f"{base}/token",
                "registration_endpoint": f"{base}/register",
                "revocation_endpoint": f"{base}/revoke",
                "response_types_supported": ["code"],
                "grant_types_supported": ["authorization_code", "refresh_token"],
                "code_challenge_methods_supported": ["S256"],
                "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
                "revocation_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic", "none"],
            },
            headers={"Cache-Control": "no-store"},
        )

    def routes(self) -> list[Route]:
        p = self.provider
        authn = ClientAuthenticator(p)  # type: ignore[arg-type]
        register = RegistrationHandler(p, ClientRegistrationOptions(enabled=True))  # type: ignore[arg-type]
        meta = ["GET", "OPTIONS"]
        post = ["POST", "OPTIONS"]
        return [
            Route(
                "/.well-known/oauth-protected-resource",
                _cors(request_response(self.resource_metadata), meta),
                methods=meta,
            ),
            Route(
                "/.well-known/oauth-protected-resource/mcp",
                _cors(request_response(self.resource_metadata), meta),
                methods=meta,
            ),
            Route(
                "/.well-known/oauth-authorization-server",
                _cors(request_response(self.server_metadata), meta),
                methods=meta,
            ),
            Route(
                "/authorize",
                _limited(request_response(AuthorizationHandler(p).handle)),  # type: ignore[arg-type]
                methods=["GET", "POST"],
            ),
            Route("/token", _cors(_limited(request_response(TokenHandler(p, authn).handle)), post), methods=post),  # type: ignore[arg-type]
            Route("/register", _cors(_limited(request_response(register.handle)), post), methods=post),
            Route("/revoke", _cors(_limited(request_response(RevocationHandler(p, authn).handle)), post), methods=post),  # type: ignore[arg-type]
        ]


# ---- console API: the consent step and the list of connected apps ---------------------------------

router = APIRouter(prefix="/api/v1/oauth")


class TicketIn(BaseModel):
    ticket: str = Field(max_length=8192)


class ApproveIn(TicketIn):
    agent_id: str
    create: bool = Field(default=False, description="Register agent_id as a new agent first.")
    name: str | None = None
    description: str = ""


def _owner(request: Request) -> tuple[Hub, OAuth, str]:
    actor = request.state.actor
    if not actor.is_admin:
        raise Forbidden("Only the owner can approve sign-ins.")
    return request.app.state.hub, request.app.state.oauth, actor.workspace_id


def _open(oauth: OAuth, ticket: str) -> dict[str, Any]:
    data = oauth.tickets.open(ticket)
    if data is None:
        raise Invalid("This sign-in request has expired. Start again from the app.")
    return data


@router.post("/inspect")
async def inspect(body: TicketIn, request: Request) -> dict[str, Any]:
    hub, oauth, ws = _owner(request)
    data = _open(oauth, body.ticket)
    async with hub.db.session() as s:
        client = await svc.get_client(s, data["c"])
        if client is None:
            raise Invalid("That app's registration is gone. Start again from the app.")
        suggested = suggest_agent_id(client.name)
        existing = await s.get(Agent, (ws, suggested))
    return {
        "app": client.name,
        "app_uri": client.info.get("client_uri"),
        "redirect_uri": data["r"],
        "redirect_host": urlsplit(data["r"]).hostname or data["r"],
        "suggested_id": suggested,
        "suggested_exists": bool(existing and existing.kind == "agent"),
        "expires_at": data["exp"],
    }


@router.post("/approve")
async def approve(body: ApproveIn, request: Request) -> dict[str, str]:
    hub, oauth, ws = _owner(request)
    data = _open(oauth, body.ticket)
    async with hub.db.session() as s:
        client = await svc.get_client(s, data["c"])
        if client is None:
            raise Invalid("That app's registration is gone. Start again from the app.")
        if body.create:
            await accounts_svc.check_agent_quota(s, hub.settings, ws)
            created = await agents_svc.create_agent(
                s, ws, body.agent_id, body.name, description=body.description, issue_token=False
            )
            agent_id = created.agent.id
        else:
            agent = await agents_svc.get_agent(s, ws, body.agent_id)
            if agent.id == OWNER_ID or agent.kind != "agent":
                raise Invalid("Apps sign in as an agent, never as you.")
            if not agent.is_active:
                raise Invalid(f"@{agent.id} is paused. Resume it first.")
            agent_id = agent.id
        code = await svc.create_code(
            s,
            client_id=client.id,
            ws=ws,
            agent_id=agent_id,
            data={
                "redirect_uri": data["r"],
                "redirect_uri_provided_explicitly": data["x"],
                "code_challenge": data["ch"],
                "scopes": data["sc"],
                "resource": data["rs"],
            },
        )
    return {"redirect_to": construct_redirect_uri(data["r"], code=code, state=data["s"]), "agent": agent_id}


@router.post("/deny")
async def deny(body: TicketIn, request: Request) -> dict[str, str]:
    _, oauth, _ = _owner(request)
    data = _open(oauth, body.ticket)
    return {
        "redirect_to": construct_redirect_uri(
            data["r"], error="access_denied", error_description="The owner turned it away.", state=data["s"]
        )
    }


@router.get("/connections")
async def connections(request: Request) -> dict[str, list[ConnectionOut]]:
    hub, _, ws = _owner(request)
    async with hub.db.session() as s:
        return {"connections": await svc.list_connections(s, ws)}


class ConnectionPatch(BaseModel):
    paused: bool


@router.patch("/connections/{grant_id}", status_code=204)
async def pause_connection(grant_id: int, body: ConnectionPatch, request: Request) -> Response:
    """Pause or resume one app link. Paused, the app keeps its sign-in but every request is refused."""
    hub, _, ws = _owner(request)
    async with hub.db.session() as s:
        await svc.set_paused(s, grant_id, ws, body.paused)
    hub.token_cache.clear()
    return Response(status_code=204)


@router.delete("/connections/{grant_id}", status_code=204)
async def disconnect(grant_id: int, request: Request) -> Response:
    hub, _, ws = _owner(request)
    async with hub.db.session() as s:
        await svc.revoke(s, grant_id, ws)
    hub.token_cache.clear()
    return Response(status_code=204)
