"""ASGI application: REST API + MCP endpoint + web console, sharing one Hub."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.gzip import GZipMiddleware

from backbone import __version__
from backbone.answerer import Answerer
from backbone.api.accounts import router as accounts_router
from backbone.api.answers import router as answers_router
from backbone.api.chat import router as chat_router
from backbone.api.mode import router as mode_router
from backbone.api.playbooks import router as playbooks_router
from backbone.api.routes import router
from backbone.api.usage import router as usage_router
from backbone.auth import AuthMiddleware
from backbone.config import Settings, load_settings
from backbone.console import STATIC_DIR, Assets, console_routes
from backbone.dispatch import Dispatcher
from backbone.hub import Hub
from backbone.integrations import capture_page, webhook_route
from backbone.integrations import router as integrations_router
from backbone.logging_setup import configure_logging
from backbone.mcp_server import build_mcp
from backbone.middleware import AccessLogMiddleware, McpCORSMiddleware, SecurityHeadersMiddleware
from backbone.oauth import OAuth
from backbone.oauth import router as oauth_router
from backbone.services.errors import HubError

log = logging.getLogger("backbone")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    hub = Hub(settings)
    mcp = build_mcp(hub)
    dispatcher = hub.dispatcher = Dispatcher(hub, mcp)
    answerer = hub.answerer = Answerer(hub)
    # MCPServer configures logging on construction; ours goes on top.
    configure_logging(settings.log_level, settings.log_format)

    mcp_app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        # Stateless: every request stands alone, so a server restart never strands a client's session.
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=settings.mcp_allowed_hosts(),
            allowed_origins=settings.mcp_allowed_origins(),
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        await hub.start()
        await dispatcher.start()
        await answerer.start()
        await hub.relay.start()
        await hub.autopilot.start()
        if settings.admin_token_generated:
            log.info("admin token (console sign-in) is in %s", settings.data_dir / "admin_token")
        log.info("Backbone %s ready: console %s  MCP %s/mcp", __version__, settings.base_url, settings.base_url)
        async with mcp.session_manager.run():
            yield
        await hub.autopilot.stop()
        await hub.relay.stop()
        await answerer.stop()
        await dispatcher.stop()
        await hub.stop()

    app = FastAPI(
        title="Backbone",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url="/api/v1/openapi.json",
    )
    app.state.hub = hub
    app.state.mcp = mcp

    @app.exception_handler(HubError)
    async def hub_error(_: Request, exc: HubError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status_code)

    app.include_router(accounts_router)
    app.include_router(router)
    app.include_router(usage_router)
    app.include_router(answers_router)
    app.include_router(playbooks_router)
    app.include_router(integrations_router)
    app.include_router(chat_router)
    app.include_router(mode_router)
    app.router.routes.append(webhook_route(hub))
    app.router.routes.append(capture_page())
    if settings.oauth_enabled:
        oauth = OAuth(hub)
        app.state.oauth = oauth
        app.include_router(oauth_router)
        app.router.routes.extend(oauth.routes())
    # The MCP route goes straight onto the app (no Mount), so /mcp never redirects to /mcp/.
    app.router.routes.extend(mcp_app.routes)

    @app.get("/healthz", include_in_schema=False)
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    if settings.openai_apps_challenge:
        # ChatGPT's app directory checks that you control the MCP host by fetching this token.
        @app.get("/.well-known/openai-apps-challenge", include_in_schema=False)
        async def openai_apps_challenge() -> PlainTextResponse:
            return PlainTextResponse(settings.openai_apps_challenge or "")

    app.router.routes.extend(console_routes())
    app.mount("/static", Assets(directory=STATIC_DIR), name="static")

    # Added innermost first: AccessLog(SecurityHeaders(Auth(app))).
    app.add_middleware(AuthMiddleware, hub=hub)
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.secure_cookies)
    app.add_middleware(AccessLogMiddleware)
    if settings.cors_origins:
        # Outside auth, so browser preflights to /mcp are answered without a token.
        app.add_middleware(McpCORSMiddleware, origins=settings.cors_origins)
    # Outermost, so everything is compressed for slow phone connections. Event streams pass through as is.
    app.add_middleware(GZipMiddleware, minimum_size=800)
    return app
