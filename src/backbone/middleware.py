"""Request logging and security headers (pure ASGI, so streaming responses pass straight through)."""

from __future__ import annotations

import logging
import time

from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = logging.getLogger("backbone.http")

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
    (b"cross-origin-opener-policy", b"same-origin"),
]


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, hsts: bool = False) -> None:
        self.app = app
        self.extra = list(SECURITY_HEADERS)
        if hsts:
            self.extra.append((b"strict-transport-security", b"max-age=63072000; includeSubDomains"))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        is_page = not (path.startswith("/api/") or path.startswith("/mcp"))

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}
                headers += [(k, v) for k, v in self.extra if k not in present]
                if is_page and b"content-security-policy" not in present:
                    headers.append((b"content-security-policy", CSP.encode()))
                if not is_page and b"cache-control" not in present:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


class AccessLogMiddleware:
    """One line per request: method, path (never the query string), status, duration, caller."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            path: str = scope["path"]
            if not path.startswith("/static/") and path not in ("/api/v1/health",):
                actor = scope.get("state", {}).get("actor")
                log.info(
                    "%s %s %s %.0fms",
                    scope["method"],
                    path,
                    status,
                    (time.perf_counter() - start) * 1000,
                    extra={"actor": getattr(actor, "id", None), "status": status, "path": path},
                )


class McpCORSMiddleware:
    """CORS for /mcp only, for browser-based MCP clients on the listed origins. Sits outside auth, so a
    preflight (which carries no token) gets its answer. No credentials: browsers never send the console
    cookie cross-site, so the cookie CSRF guard in backbone.auth still holds. Everything else stays
    same-origin."""

    def __init__(self, app: ASGIApp, origins: list[str]) -> None:
        self.app = app
        self.cors = CORSMiddleware(
            app,
            allow_origins=[o.rstrip("/") for o in origins],
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["authorization", "content-type", "mcp-protocol-version", "mcp-session-id", "last-event-id"],
            expose_headers=["mcp-session-id", "www-authenticate"],
            allow_credentials=False,
            max_age=600,
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (scope["path"] == "/mcp" or scope["path"].startswith("/mcp/")):
            await self.cors(scope, receive, send)
        else:
            await self.app(scope, receive, send)
