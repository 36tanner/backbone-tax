"""Slack, Teams and Outlook: signed requests in, replies and pings out, approval before anything is posted.

Slack's Web API and the Teams/Outlook workflows are stood in for by a small local server that records calls."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import httpx2
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from backbone.config import Settings

from .conftest import Server, _free_port

SIGNING = "0123456789abcdef0123456789abcdef"


class Fake:
    """Slack's Web API, Slack's response_url and a Workflows webhook, recording what they're sent."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self._ts = 100

    async def api(self, request: Request) -> JSONResponse:
        method = request.path_params["method"]
        body = await request.json()
        self.calls.append((method, body))
        if method == "auth.test":
            return JSONResponse({"ok": True, "team_id": "T1", "team": "Acme", "user_id": "UBOT"})
        if method == "users.info":
            names = {"UOWNER": "Sam", "UX": "Robin"}
            return JSONResponse({"ok": True, "user": {"profile": {"display_name": names.get(body["user"], "Kim")}}})
        if method == "conversations.open":
            return JSONResponse({"ok": True, "channel": {"id": "D1"}})
        if method == "chat.getPermalink":
            return JSONResponse({"ok": True, "permalink": "https://acme.slack.com/archives/C1/p1"})
        self._ts += 1
        return JSONResponse({"ok": True, "ts": f"{self._ts}.0"})

    async def record(self, request: Request) -> JSONResponse:
        self.calls.append((request.url.path.strip("/"), await request.json()))
        return JSONResponse({"ok": True})

    def sent(self, method: str) -> list[dict[str, Any]]:
        return [b for m, b in self.calls if m == method]


@pytest.fixture
def fake() -> Iterator[Fake]:
    f = Fake()
    app = Starlette(
        routes=[
            Route("/api/{method}", f.api, methods=["POST"]),
            Route("/respond/{n}", f.record, methods=["POST"]),
            Route("/workflow/{n}", f.record, methods=["POST"]),
        ]
    )
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=f.port, log_config=None, access_log=False))
    thread = threading.Thread(target=lambda: asyncio.run(srv.serve()), daemon=True)
    thread.start()
    while not srv.started:
        time.sleep(0.02)
    yield f
    srv.should_exit = True
    thread.join(timeout=10)


@pytest.fixture
def settings(settings: Settings, fake: Fake) -> Settings:
    return settings.model_copy(update={"slack_api_url": f"{fake.url}/api", "chat_ping_delay_seconds": 0})


async def until(check: Callable[[], Any], within: float = 10) -> Any:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        got = check()
        if got:
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("timed out")


async def poll(check: Callable[[], Awaitable[Any]], within: float = 10) -> Any:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        got = await check()
        if got:
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("timed out")


def slack_headers(raw: bytes, secret: str = SIGNING, ts: int | None = None, form: bool = False) -> dict[str, str]:
    ts = ts or int(time.time())
    sig = "v0=" + hmac.new(secret.encode(), f"v0:{ts}:".encode() + raw, hashlib.sha256).hexdigest()
    kind = "application/x-www-form-urlencoded" if form else "application/json"
    return {"X-Slack-Request-Timestamp": str(ts), "X-Slack-Signature": sig, "Content-Type": kind}


async def slack_event(hook: str, event: dict[str, Any], **kw: Any) -> httpx2.Response:
    raw = json.dumps({"type": "event_callback", "team_id": "T1", "event": event}).encode()
    async with httpx2.AsyncClient() as c:
        return await c.post(hook, content=raw, headers=slack_headers(raw, **kw))


async def slack_action(hook: str, fake: Fake, action: str, value: str, user: str = "UOWNER") -> httpx2.Response:
    payload = {
        "type": "block_actions",
        "team": {"id": "T1"},
        "user": {"id": user},
        "actions": [{"action_id": action, "value": value}],
        "response_url": f"{fake.url}/respond/1",
        "trigger_id": "trig",
    }
    raw = urlencode({"payload": json.dumps(payload)}).encode()
    async with httpx2.AsyncClient() as c:
        return await c.post(hook, content=raw, headers=slack_headers(raw, form=True))


async def test_slack(server: Server, fake: Fake) -> None:
    claude = await server.add_agent("claude-code")
    async with server.client() as owner:
        r = await owner.post("/api/v1/integrations", json={"kind": "slack", "name": "Backbone"})
        assert r.status_code == 201, r.text
        conn = r.json()
        hook = conn["url"]
        assert conn["manifest"]["settings"]["event_subscriptions"]["request_url"] == hook
        assert conn["vault"] == {"bot_token": False, "signing_secret": False}

        # Slack checks the URL while you create the app, before there's a secret to sign with.
        async with httpx2.AsyncClient() as c:
            r = await c.post(hook, json={"type": "url_verification", "challenge": "abc"})
            assert r.json() == {"challenge": "abc"}

        r = await owner.put(f"/api/v1/integrations/{conn['id']}/vault", json={"bot_token": "nope"})
        assert r.status_code == 422
        r = await owner.put(
            f"/api/v1/integrations/{conn['id']}/vault", json={"bot_token": "xoxb-1", "signing_secret": SIGNING}
        )
        assert r.status_code == 200, r.text
        conn = r.json()
        assert conn["vault"] == {"bot_token": True, "signing_secret": True}
        assert conn["options"]["team_id"] == "T1" and conn["options"]["bot_user"] == "UBOT"
        assert "xoxb" not in r.text and SIGNING not in r.text

    # Unsigned, badly signed, stale or from another Slack workspace: nothing happens.
    ev = {"type": "app_mention", "channel": "C1", "user": "UOWNER", "text": "<@UBOT> hi", "ts": "1.0"}
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook, json={"type": "event_callback", "event": ev})).status_code == 401
    assert (await slack_event(hook, ev, secret="f" * 32)).status_code == 401
    assert (await slack_event(hook, ev, ts=int(time.time()) - 3600)).status_code == 401

    # Link your own account with a one-time code, sent to the bot in a DM.
    async with server.client() as owner:
        code = (await owner.post(f"/api/v1/integrations/{conn['id']}/link")).json()["code"]
    dm = {"type": "message", "channel_type": "im", "channel": "D1", "ts": "2.0"}
    await slack_event(hook, {**dm, "user": "UX", "text": "link 0000-0000"})
    await until(lambda: any("didn't match" in b["text"] for b in fake.sent("chat.postMessage")))
    await slack_event(hook, {**dm, "user": "UOWNER", "text": f"link {code}", "ts": "2.1"})
    await until(lambda: any(b["text"].startswith("Linked") for b in fake.sent("chat.postMessage")))
    async with server.client() as owner:
        r = await owner.patch(
            f"/api/v1/integrations/{conn['id']}/chat", json={"answerer": "claude-code", "pings": True}
        )
        assert r.status_code == 200, r.text
        assert r.json()["options"]["owner"] == "UOWNER" and r.json()["options"]["answerer"] == "claude-code"
        assert (
            await owner.patch(f"/api/v1/integrations/{conn['id']}/chat", json={"answerer": "nobody"})
        ).status_code == 422

    # Mention the app in a channel: a Backbone thread, handed to the answerer.
    r = await slack_event(hook, {**ev, "text": "<@UBOT> draft the release notes", "ts": "3.0"})
    assert r.status_code == 200
    note = await until(lambda: [b for b in fake.sent("chat.postMessage") if b["text"].startswith("On it")])
    assert note[0]["channel"] == "C1" and note[0]["thread_ts"] == "3.0" and "@claude-code" in note[0]["text"]
    async with server.client(claude) as c:
        inbox = (await c.get("/api/v1/inbox")).json()
        assert len(inbox["mentions_you"]) == 1
        thread_id = inbox["threads"][0]["thread_id"]
        assert inbox["threads"][0]["messages"][0]["body"] == "draft the release notes"

    # Someone you haven't allowed can't start anything...
    await slack_event(hook, {**ev, "user": "UX", "text": "<@UBOT> do my work", "ts": "4.0"})
    await until(lambda: fake.sent("chat.postEphemeral"))

    # ...but their replies in a thread you started come along, quoted, waking nobody.
    await slack_event(
        hook, {"type": "message", "channel": "C1", "user": "UX", "text": "@claude-code also X", "ts": "3.5",
               "thread_ts": "3.0"}
    )  # fmt: skip
    async with server.client() as owner:

        async def thread() -> dict[str, Any] | None:
            t = (await owner.get(f"/api/v1/threads/{thread_id}?mark_read=false")).json()
            return t if len(t["messages"]) == 2 else None

        quoted = (await poll(thread))["messages"][1]
        assert quoted["author"] == conn["agent"] and quoted["body"].startswith("**Robin** (Slack):")
        assert "@​claude-code" in quoted["body"] and "claude-code" not in quoted["mentions"]

    # The agent's reply goes back to the Slack thread, under its own name.
    async with server.client(claude) as c:
        r = await c.post(f"/api/v1/threads/{thread_id}/messages", json={"body": "Here's a **draft**."})
        assert r.status_code == 201, r.text
    reply = await until(lambda: [b for b in fake.sent("chat.postMessage") if "draft*" in b["text"]])
    assert reply[0]["channel"] == "C1" and reply[0]["thread_ts"] == "3.0" and reply[0]["username"] == "claude-code"
    assert reply[0]["text"] == "Here's a *draft*."

    # With approval on, agents' posts wait in the outbox (and your DM) until you send them.
    async with server.client() as owner:
        await owner.patch(f"/api/v1/integrations/{conn['id']}/chat", json={"review": True})
    async with server.client(claude) as c:
        await c.post(f"/api/v1/threads/{thread_id}/messages", json={"body": "Shipping it tonight."})
    held = await until(lambda: [b for b in fake.sent("chat.postMessage") if "wants to post" in b["text"]])
    assert held[0]["channel"] == "D1" and held[0]["blocks"]
    assert not [b for b in fake.sent("chat.postMessage") if b["text"] == "Shipping it tonight."]
    async with server.client() as owner:
        items = (await owner.get("/api/v1/outbox")).json()["items"]
        assert len(items) == 1 and items[0]["status"] == "pending" and items[0]["text"] == "Shipping it tonight."
        r = await owner.post(f"/api/v1/outbox/{items[0]['id']}/send", json={"text": "Shipping it tomorrow."})
        assert r.json() == {"ok": True, "detail": ""}
        assert (await owner.post(f"/api/v1/outbox/{items[0]['id']}/send", json={})).status_code == 409
        assert (await owner.get("/api/v1/outbox?status=sent")).json()["items"][0]["text"] == "Shipping it tomorrow."
    assert [b for b in fake.sent("chat.postMessage") if b["text"] == "Shipping it tomorrow." and b["channel"] == "C1"]

    # Discard from the Slack DM's button; only you can press it.
    async with server.client(claude) as c:
        await c.post(f"/api/v1/threads/{thread_id}/messages", json={"body": "Draft two."})
    async with server.client() as owner:

        async def held_items() -> list[dict[str, Any]]:
            return (await owner.get("/api/v1/outbox")).json()["items"]

        items = await poll(held_items)
    await slack_action(hook, fake, "outbox_discard", str(items[0]["id"]), user="UX")
    await until(lambda: any("Only" in b.get("text", "") for b in fake.sent("respond/1")))
    await slack_action(hook, fake, "outbox_discard", str(items[0]["id"]))
    await until(lambda: any(b.get("text", "").startswith("Discarded") for b in fake.sent("respond/1")))
    async with server.client() as owner:
        assert (await owner.get("/api/v1/outbox")).json()["items"] == []

    # An agent that needs you gets you a DM ping, which becomes a thread there.
    async with server.client(claude) as c:
        await c.post("/api/v1/threads", json={"title": "Budget", "body": "@owner which card should I use?"})
    ping = await until(lambda: [b for b in fake.sent("chat.postMessage") if "needs you in" in b["text"]])
    assert ping[0]["channel"] == "D1" and "Budget" in ping[0]["text"]

    async with server.client() as owner:
        assert (await owner.post(f"/api/v1/integrations/{conn['id']}/test")).json() == {"ok": True}
        assert any("Backbone test" in b["text"] for b in fake.sent("chat.postMessage"))
        # Paused: Slack gets a polite 200 and nothing is posted anywhere.
        await owner.patch(f"/api/v1/integrations/{conn['id']}", json={"paused": True})
    before = len(fake.calls)
    assert (await slack_event(hook, {**ev, "text": "<@UBOT> anyone?", "ts": "9.0"})).status_code == 200
    await asyncio.sleep(0.3)
    assert len(fake.calls) == before


def teams_headers(raw: bytes, token: str) -> dict[str, str]:
    sig = base64.b64encode(hmac.new(base64.b64decode(token), raw, hashlib.sha256).digest()).decode()
    return {"Authorization": f"HMAC {sig}", "Content-Type": "application/json"}


async def teams_message(hook: str, token: str, text: str, user: str, mid: str) -> httpx2.Response:
    activity = {
        "type": "message",
        "id": mid,
        "text": f"<at>Backbone</at> {text}",
        "from": {"id": f"29:{user}", "name": "Sam" if user == "AAD-OWNER" else "Robin", "aadObjectId": user},
        "conversation": {"id": "19:abc@thread.tacv2;messageid=1700"},
        "entities": [{"type": "mention", "text": "<at>Backbone</at>", "mentioned": {"id": "28:hook", "name": "B"}}],
    }
    raw = json.dumps(activity).encode()
    async with httpx2.AsyncClient() as c:
        return await c.post(hook, content=raw, headers=teams_headers(raw, token))


async def test_teams_and_outlook(server: Server, fake: Fake) -> None:
    claude = await server.add_agent("claude-code")
    token = base64.b64encode(secrets.token_bytes(32)).decode()
    async with server.client() as owner:
        teams = (await owner.post("/api/v1/integrations", json={"kind": "teams"})).json()
        assert teams["vault"] == {"workflow_url": False, "hmac_secret": False}
        base = f"/api/v1/integrations/{teams['id']}"
        assert (await owner.put(f"{base}/vault", json={"hmac_secret": "not base64!"})).status_code == 422
        assert (await owner.put(f"{base}/vault", json={"workflow_url": "http://example.com/x"})).status_code == 422
        assert (await owner.put(f"{base}/vault", json={"bot_token": "xoxb-1"})).status_code == 422
        r = await owner.put(f"{base}/vault", json={"hmac_secret": token, "workflow_url": f"{fake.url}/workflow/t"})
        assert r.json()["vault"] == {"workflow_url": True, "hmac_secret": True}
        await owner.patch(f"{base}/chat", json={"answerer": "claude-code"})
        code = (await owner.post(f"{base}/link")).json()["code"]

    hook = teams["url"]
    raw = b'{"type":"message","text":"hi"}'
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook, content=raw, headers={"Authorization": "HMAC bm9wZQ=="})).status_code == 401

    r = await teams_message(hook, token, "Summarise the sprint", "AAD-STRANGER", "m0")
    assert "only takes requests" in r.json()["text"]
    r = await teams_message(hook, token, f"link {code}", "AAD-OWNER", "m1")
    assert r.json()["text"].startswith("Linked")
    r = await teams_message(hook, token, "Summarise the sprint", "AAD-OWNER", "m2")
    assert r.json()["type"] == "message" and "@claude-code" in r.json()["text"]
    async with server.client(claude) as c:
        mention = (await c.get("/api/v1/inbox")).json()["threads"][0]
        assert mention["messages"][0]["body"] == "Summarise the sprint"
        # The reply goes to your workflow as a card, with the Teams conversation to answer in.
        await c.post(f"/api/v1/threads/{mention['thread_id']}/messages", json={"body": "Sprint 12: 9 of 11 done."})
    card = await until(lambda: [b for b in fake.sent("workflow/t") if b["kind"] == "message"])
    assert card[0]["reply_to"] == "19:abc@thread.tacv2;messageid=1700"
    assert card[0]["attachments"][0]["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert "9 of 11" in card[0]["text"]

    # Outlook: pings and a daily digest through a workflow that emails you.
    async with server.client() as owner:
        outlook = (await owner.post("/api/v1/integrations", json={"kind": "outlook"})).json()
        base = f"/api/v1/integrations/{outlook['id']}"
        assert (await owner.post(f"{base}/link")).status_code == 422
        await owner.put(f"{base}/vault", json={"workflow_url": f"{fake.url}/workflow/o"})
        hour = datetime.now(UTC).hour
        r = await owner.patch(f"{base}/chat", json={"pings": True, "digest_hour": hour, "tz": "UTC"})
        assert r.status_code == 200, r.text
        assert (await owner.patch(f"{base}/chat", json={"tz": "Mars/Base"})).status_code == 422
    async with server.client(claude) as c:
        await c.post("/api/v1/threads", json={"title": "Invoices", "body": "@owner approve the March invoice?"})
    ping = await until(lambda: [b for b in fake.sent("workflow/o") if b["kind"] == "ping"])
    assert "Invoices" in ping[0]["subject"] and ping[0]["link"].endswith(f"/#/threads/{ping[0]['thread']['id']}")

    relay = server.app.state.hub.relay
    loop = next(iter(relay._tasks)).get_loop()
    sent = asyncio.run_coroutine_threadsafe(relay.digest_due(), loop).result(10)
    assert sent == 1
    digest = [b for b in fake.sent("workflow/o") if b["kind"] == "digest"]
    assert len(digest) == 1 and "approve the March invoice" in digest[0]["text"]
    assert asyncio.run_coroutine_threadsafe(relay.digest_due(), loop).result(10) == 0  # once a day
