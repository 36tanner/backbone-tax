"""Serving the console fast: versioned assets cached for a year, a service worker for the app shell, and
the page itself always fresh.

The page names its script and stylesheet with a version taken from the files themselves, so a browser (or
the service worker) can keep them forever and still never run yesterday's code against today's API.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from starlette.responses import HTMLResponse, Response
from starlette.routing import Route
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

STATIC_DIR = Path(__file__).parent / "web" / "static"
SHELL = ("app.js", "app.css", "flags.js")
YEAR = "public, max-age=31536000, immutable"


def asset_version() -> str:
    """Changes whenever a shell file changes. Size and mtime are enough and cost three stat calls."""
    h = hashlib.sha256()
    for name in SHELL:
        st = (STATIC_DIR / name).stat()
        h.update(f"{name}:{st.st_size}:{st.st_mtime_ns}".encode())
    return h.hexdigest()[:12]


class Assets(StaticFiles):
    """Static files with cache headers: versioned URLs keep for a year, the font for a month, the rest
    revalidates (a cheap 304 when nothing changed)."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            if b"v=" in scope.get("query_string", b""):
                response.headers["cache-control"] = YEAR
            elif path.startswith(("fonts/", "icons/")):
                response.headers["cache-control"] = "public, max-age=2592000"
            else:
                response.headers["cache-control"] = "no-cache"
        return response


def console_routes() -> list[Route]:
    page = STATIC_DIR / "index.html"
    worker = STATIC_DIR / "sw.js"

    async def index(_: object) -> HTMLResponse:
        v = asset_version()
        html = page.read_text(encoding="utf-8").replace('.js"', f'.js?v={v}"').replace('.css"', f'.css?v={v}"')
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    async def service_worker(_: object) -> Response:
        # Served from the root so it can look after the whole console; its bytes change with the version,
        # which is how browsers know to install the new one.
        body = worker.read_text(encoding="utf-8").replace("__VERSION__", asset_version())
        return Response(body, media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    return [Route("/", index, methods=["GET"]), Route("/sw.js", service_worker, methods=["GET"])]
