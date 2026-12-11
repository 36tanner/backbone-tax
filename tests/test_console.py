"""The console loads fast and never runs stale code: versioned assets keep for a year, the page and the
service worker always revalidate, and big responses are compressed for phones."""

from __future__ import annotations

import re

import httpx2

from .conftest import Server


async def test_console_is_fast_and_fresh(server: Server) -> None:
    async with httpx2.AsyncClient(base_url=server.url) as c:
        page = await c.get("/")
        assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
        js = re.search(r'src="(/static/app\.js\?v=([0-9a-f]{12}))"', page.text)
        css = re.search(r'href="(/static/app\.css\?v=[0-9a-f]{12})"', page.text)
        assert js and css, page.text
        assert 'rel="manifest"' in page.text and "viewport-fit=cover" in page.text

        # Versioned files keep for a year; the same file without a version revalidates.
        r = await c.get(js.group(1))
        assert r.status_code == 200 and "immutable" in r.headers["cache-control"]
        assert (await c.get("/static/flags.js")).headers["cache-control"] == "no-cache"
        assert "max-age" in (await c.get("/static/fonts/archivo.woff2")).headers["cache-control"]

        # Compressed when the browser asks (httpx decodes it for us).
        r = await c.get(css.group(1), headers={"Accept-Encoding": "gzip"})
        assert r.headers.get("content-encoding") == "gzip"

        # The service worker comes from the root, carries the same version, and is never cached.
        sw = await c.get("/sw.js")
        assert sw.status_code == 200 and sw.headers["content-type"].startswith("text/javascript")
        assert sw.headers["cache-control"] == "no-cache" and f"'{js.group(2)}'" in sw.text

        manifest = (await c.get("/static/app.webmanifest")).json()
        assert manifest["start_url"] == "/" and manifest["display"] == "standalone"
        for icon in manifest["icons"]:
            assert (await c.get(icon["src"])).status_code == 200

    # The API stays uncached, compressed or not.
    async with server.client() as owner:
        r = await owner.get("/api/v1/needs", headers={"Accept-Encoding": "gzip"})
        assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
        assert r.json()["profile"] is None
