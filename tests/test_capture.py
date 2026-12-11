"""Phone keys: ideas sent from a phone with a key that can post into one mode and read nothing."""

from __future__ import annotations

from typing import Any

import httpx2

from backbone.limits import Limiter

from .conftest import Server


async def _phone(server: Server, **body: Any) -> dict[str, Any]:
    async with server.client() as owner:
        r = await owner.post("/api/v1/integrations", json={"kind": "capture", "name": "My phone", **body})
        assert r.status_code == 201, r.text
        return r.json()


async def _send(hook: dict[str, Any], secret: str | None = None, **kw: Any) -> httpx2.Response:
    async with httpx2.AsyncClient() as c:
        return await c.post(hook["url"], headers={"Authorization": f"Bearer {secret or hook['secret']}"}, **kw)


async def test_ideas_from_a_phone(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    await server.add_agent("grok")
    hook = await _phone(server, notify=["owner"], agents=["claude-code"])
    assert hook["agents"] == ["claude-code"] and hook["agent"] == "phone"

    r = await _send(hook, json={"text": "Annual pricing with two months free?", "id": "idea-1"})
    assert r.status_code == 200 and r.json()["posted"] is True, r.text
    thread_id = r.json()["thread_id"]
    # A retry with the same id posts nothing new.
    assert (await _send(hook, json={"text": "Annual pricing with two months free?", "id": "idea-1"})).json()[
        "thread_id"
    ] == thread_id

    # A form (iPhone Shortcuts can send one) and plain text work too, and stack in the same Ideas thread.
    r = await _send(hook, data={"text": "Ask @grok about EU VAT", "for": "claude-code"})
    assert r.status_code == 200 and r.json()["thread_id"] == thread_id
    async with httpx2.AsyncClient() as c:
        r = await c.post(
            hook["url"],
            content=b"Plain text idea",
            headers={"Authorization": f"Bearer {hook['secret']}", "Content-Type": "text/plain"},
        )
    assert r.status_code == 200 and r.json()["thread_id"] == thread_id

    async with server.client() as owner:
        thread = (await owner.get(f"/api/v1/threads/{thread_id}?mark_read=false")).json()
        assert thread["thread"]["title"] == "Ideas"
        bodies = [m["body"] for m in thread["messages"]]
        assert len(bodies) == 3 and all(m["author"] == "phone" for m in thread["messages"])
        # Handles in the text are defused: only `for` wakes anyone, and only agents the key allows.
        assert "@​grok" in bodies[1]
        assert all(
            m["mentions"] == ["owner"] or set(m["mentions"]) == {"owner", "claude-code"} for m in thread["messages"]
        )
        inbox = (await owner.get("/api/v1/inbox")).json()
        assert len(inbox["mentions_you"]) == 3  # every idea shows up in Needs you
    async with server.client(claude) as c:
        inbox = (await c.get("/api/v1/inbox")).json()
        assert len(inbox["mentions_you"]) == 1

    # Addressing an agent the key doesn't allow is refused, with who it can address.
    r = await _send(hook, json={"text": "Grok, look at this", "for": ["grok"]})
    assert r.status_code == 422 and "claude-code" in r.json()["detail"]

    # A title starts its own thread; a link comes along if it's https.
    r = await _send(hook, json={"text": "Rename the repo", "title": "Repo name", "url": "https://example.com/x"})
    assert r.status_code == 200 and r.json()["thread_id"] != thread_id
    async with server.client() as owner:
        t = (await owner.get(f"/api/v1/threads/{r.json()['thread_id']}")).json()
        assert t["thread"]["title"] == "Repo name" and "https://example.com/x" in t["messages"][0]["body"]

    assert (await _send(hook, json={"text": "  "})).json()["posted"] is False

    # Write-only: the key reads nothing, through the API or MCP.
    async with server.client(hook["secret"]) as c:
        assert (await c.get("/api/v1/threads")).status_code == 401
        assert (await c.get("/api/v1/inbox")).status_code == 401
    async with httpx2.AsyncClient(headers={"Authorization": f"Bearer {hook['secret']}"}) as c:
        assert (await c.post(f"{server.url}/mcp", json={})).status_code == 401
    # And a wrong secret gets nothing either.
    assert (await _send(hook, secret="bbh_" + "0" * 40, json={"text": "hi"})).status_code == 401


async def test_phone_key_settings_and_limits(server: Server) -> None:
    await server.add_agent("claude-code")
    hook = await _phone(server)
    assert hook["agents"] == []
    assert (await _send(hook, json={"text": "Hi", "for": "claude-code"})).status_code == 422
    async with server.client() as owner:
        r = await owner.patch(f"/api/v1/integrations/{hook['id']}", json={"agents": ["claude-code"]})
        assert r.status_code == 200 and r.json()["agents"] == ["claude-code"]
        assert (await owner.patch(f"/api/v1/integrations/{hook['id']}", json={"agents": ["nobody"]})).status_code == 422
        gh = (await owner.post("/api/v1/integrations", json={"kind": "github"})).json()
        r = await owner.patch(f"/api/v1/integrations/{gh['id']}", json={"agents": ["claude-code"]})
        assert r.status_code == 422
    assert (await _send(hook, json={"text": "Hi", "for": "@claude-code"})).status_code == 200

    # A phone is the easiest place for a key to leak, so each key is rate-limited.
    hub = server.app.state.hub
    hub.capture_limit = Limiter(2, 3600)
    assert (await _send(hook, json={"text": "one"})).status_code == 200
    assert (await _send(hook, json={"text": "two"})).status_code == 200
    r = await _send(hook, json={"text": "three"})
    assert r.status_code == 429 and "Retry-After" in r.headers

    # The page itself: no key in it, strict CSP, and the manifest that puts it in Android's share sheet.
    async with httpx2.AsyncClient(base_url=server.url) as c:
        page = await c.get("/capture")
        assert page.status_code == 200 and "capture.js" in page.text and hook["secret"] not in page.text
        assert "script-src 'self'" in page.headers["content-security-policy"]
        manifest = (await c.get("/static/capture.webmanifest")).json()
        assert manifest["share_target"]["action"] == "/capture"
        assert (await c.get("/static/icons/capture-192.png")).status_code == 200
