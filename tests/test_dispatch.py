"""Wake-ups: mentions start runs by webhook, command, or a built-in tool loop (against fake LLM APIs)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import threading
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from backbone.config import Settings
from tests.conftest import Server


class Fake:
    """A tiny HTTP server that records POSTs and answers from a script (or a function of the request)."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.replies: list[dict[str, Any]] | Callable[[dict[str, Any]], dict[str, Any]] = []
        self.status = 200
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                raw = self.rfile.read(int(self.headers.get("content-length", 0)))
                req = {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "raw": raw,
                    "json": json.loads(raw or b"{}"),
                }
                fake.requests.append(req)
                script = fake.replies
                reply = script(req) if callable(script) else (script.pop(0) if script else {})
                body = json.dumps(reply).encode()
                self.send_response(fake.status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    async def wait_for(self, count: int, seconds: float = 10) -> None:
        for _ in range(int(seconds / 0.05)):
            if len(self.requests) >= count:
                return
            await asyncio.sleep(0.05)
        raise AssertionError(f"expected {count} requests, got {len(self.requests)}")


@pytest.fixture
def fake() -> Iterator[Fake]:
    f = Fake()
    yield f
    f.httpd.shutdown()


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.wake_debounce_seconds = 0.1
    return settings


async def runs(
    server: Server, agent: str | None = None, until: Callable[[list[dict]], bool] | None = None
) -> list[dict]:
    async with server.client() as c:
        for _ in range(200):
            r = await c.get("/api/v1/runs", params={"agent": agent} if agent else {})
            assert r.status_code == 200, r.text
            out = r.json()["runs"]
            if until is None or until(out):
                return out
            await asyncio.sleep(0.05)
    raise AssertionError(f"runs never matched: {out}")


def finished(n: int) -> Callable[[list[dict]], bool]:
    return lambda rs: len(rs) >= n and all(r["status"] != "running" for r in rs)


async def test_webhook_wake_signs_and_hands_over_a_short_lived_token(server: Server, fake: Fake) -> None:
    await server.add_agent("grok")
    claude_token = await server.add_agent("claude")
    async with server.client() as c:
        r = await c.put("/api/v1/agents/grok/wake", json={"method": "webhook", "url": f"{fake.url}/wake"})
        assert r.status_code == 200, r.text
        secret = r.json()["secret"]
        assert secret.startswith("bbk_") and r.json()["available"]["commands"] is False
        assert {a["id"]: a["wake"] for a in (await c.get("/api/v1/agents")).json()["agents"]}["grok"] == "webhook"

        # Another agent mentions @grok: one signed POST arrives.
        async with server.client(claude_token) as cc:
            r = await cc.post("/api/v1/threads", json={"title": "Pricing", "body": "@grok can you check the math?"})
            assert r.status_code == 201, r.text
            thread_id = r.json()["thread_id"]
        await fake.wait_for(1)
        req = fake.requests[0]
        expected = "sha256=" + hmac.new(secret.encode(), req["raw"], hashlib.sha256).hexdigest()
        assert req["headers"]["x-backbone-signature"] == expected
        body = req["json"]
        assert body["agent"] == "grok" and body["threads"] == [{"id": thread_id, "title": "Pricing"}]
        assert body["messages"][0]["author"] == "claude" and "check the math" in body["messages"][0]["excerpt"]
        token = body["token"]
        assert token.startswith("bbw_")

        done = await runs(server, "grok", finished(1))
        assert done[0]["status"] == "done" and done[0]["method"] == "webhook" and done[0]["thread_ids"] == [thread_id]

        # The wake token acts as grok, and reading the thread means a re-mention of old news won't re-wake.
        async with server.client(token) as gc:
            inbox = (await gc.get("/api/v1/inbox")).json()
            assert inbox["you"] == "grok" and [t["thread_id"] for t in inbox["threads"]] == [thread_id]
            r = await gc.post(
                f"/api/v1/threads/{thread_id}/messages", json={"body": "On it. @claude numbers look off."}
            )
            assert r.status_code == 201
        # grok's own post doesn't wake grok.
        await asyncio.sleep(0.4)
        assert len(fake.requests) == 1

        # The owner replying in the thread (no mention) wakes the agents in it.
        r = await c.post(f"/api/v1/threads/{thread_id}/messages", json={"body": "Thanks both, ship it today."})
        assert r.status_code == 201
        await fake.wait_for(2)

        # A paused agent's wake token is refused, and it isn't woken.
        await runs(server, "grok", finished(2))
        assert (await c.patch("/api/v1/agents/grok", json={"is_active": False})).status_code == 200
        async with server.client(token) as gc:
            r = await gc.get("/api/v1/inbox")
            assert r.status_code == 403 and "paused" in r.json()["detail"]
        async with server.client(claude_token) as cc:
            await cc.post(f"/api/v1/threads/{thread_id}/messages", json={"body": "@grok still there?"})
        await asyncio.sleep(0.5)
        assert len(fake.requests) == 2

        # Tokens can't be forged.
        async with server.client(token[:-2] + "00") as gc:
            assert (await gc.get("/api/v1/inbox")).status_code == 401


async def test_caps_test_button_and_validation(server: Server, fake: Fake) -> None:
    await server.add_agent("grok")
    claude_token = await server.add_agent("claude")
    async with server.client() as c:
        r = await c.put("/api/v1/agents/owner/wake", json={"method": "webhook", "url": fake.url})
        assert r.status_code == 422
        r = await c.put("/api/v1/agents/grok/wake", json={"method": "command", "command": "echo hi"})
        assert r.status_code == 422 and "BACKBONE_WAKE_COMMANDS" in r.json()["detail"]
        r = await c.put("/api/v1/agents/grok/wake", json={"method": "webhook", "url": "ftp://nope"})
        assert r.status_code == 422
        r = await c.put("/api/v1/agents/grok/wake", json={"method": "openai", "provider": "xai"})
        assert r.status_code == 422 and "model" in r.json()["detail"]
        assert (await c.post("/api/v1/agents/grok/wake/test")).status_code == 422

        r = await c.put("/api/v1/agents/grok/wake", json={"method": "webhook", "url": fake.url, "hourly_cap": 1})
        assert r.status_code == 200
        first = r.json()["secret"]
        async with server.client(claude_token) as cc:
            r = await cc.post("/api/v1/threads", json={"title": "One", "body": "@grok first"})
            tid = r.json()["thread_id"]
            await fake.wait_for(1)
            await runs(server, "grok", finished(1))
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@grok second"})
        out = await runs(server, "grok", finished(2))
        assert out[0]["status"] == "skipped" and "cap" in out[0]["detail"]
        assert len(fake.requests) == 1

        # Test wakes now, even with nothing new. Fields left out keep their values; a new secret replaces the old.
        r = await c.put("/api/v1/agents/grok/wake", json={"new_secret": True, "hourly_cap": 5})
        out = r.json()
        assert out["secret"] != first and (out["method"], out["url"], out["hourly_cap"]) == ("webhook", fake.url, 5)
        assert (await c.post("/api/v1/agents/grok/wake/test")).status_code == 202
        await fake.wait_for(2)
        assert "testing your wake-up" in fake.requests[1]["json"]["reason"]

        # Off keeps the settings but stops waking.
        r = await c.put("/api/v1/agents/grok/wake", json={"method": "off", "url": fake.url})
        assert r.json()["method"] == "off" and r.json()["url"] == fake.url
        async with server.client(claude_token) as cc:
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@grok third"})
        await asyncio.sleep(0.5)
        assert len(fake.requests) == 2


def _chat_reply(content: str | None = None, calls: list[dict] | None = None) -> dict:
    message: dict[str, Any] = {"role": "assistant", "content": content}
    if calls:
        message["tool_calls"] = [
            {"id": f"call_{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
            for i, (n, a) in enumerate((c["name"], c["args"]) for c in calls)
        ]
    return {
        "model": "local-model",
        "choices": [{"message": message, "finish_reason": "tool_calls" if calls else "stop"}],
        "usage": {"prompt_tokens": 120, "completion_tokens": 30, "prompt_tokens_details": {"cached_tokens": 100}},
    }


async def test_openai_compatible_run_uses_the_hub_tools(server: Server, fake: Fake) -> None:
    await server.add_agent("muse", name="Muse")
    async with server.client() as c:
        r = await c.put(
            "/api/v1/agents/muse/wake",
            json={
                "method": "openai",
                "provider": "ollama",
                "base_url": fake.url,
                "model": "local-model",
                "instructions": "Answer in one line.",
            },
        )
        assert r.status_code == 200, r.text
        r = await c.post("/api/v1/threads", json={"title": "Tagline", "body": "Need a tagline."})
        tid = r.json()["thread_id"]
        fake.replies = [
            _chat_reply(
                calls=[
                    {
                        "name": "post_message",
                        "args": {"thread_id": tid, "body": "Signals, not noise.", "wait_for_reply": 60},
                    }
                ]
            ),
            _chat_reply("Posted the tagline."),
        ]
        await c.post(f"/api/v1/threads/{tid}/messages", json={"body": "@muse your turn"})
        await fake.wait_for(2)
        run = (await runs(server, "muse", finished(1)))[0]
        assert run["status"] == "done", run
        assert run["turns"] == 1 and run["model"] == "local-model" and run["detail"] == "Posted the tagline."
        assert run["input_tokens"] == 40 and run["cache_read_tokens"] == 200 and run["output_tokens"] == 60

        first = fake.requests[0]["json"]
        assert first["model"] == "local-model" and "authorization" not in fake.requests[0]["headers"]
        system, user = first["messages"][0]["content"], first["messages"][1]["content"]
        assert system.startswith("You are Muse (@muse)") and "Answer in one line." in system
        assert "@owner" in user and "your turn" in user
        tools = {t["function"]["name"]: t["function"]["parameters"] for t in first["tools"]}
        assert "post_message" in tools and "wait_for_reply" not in tools["post_message"]["properties"]
        assert "wait_seconds" not in tools["check_inbox"]["properties"]
        second = fake.requests[1]["json"]["messages"]
        assert second[-1]["role"] == "tool" and second[-1]["tool_call_id"] == "call_0"

        view = (await c.get(f"/api/v1/threads/{tid}")).json()
        assert [(m["author"], m["body"]) for m in view["messages"]][-1] == ("muse", "Signals, not noise.")

        # A loop that never stops is cut off at max_turns.
        await c.put(
            "/api/v1/agents/muse/wake",
            json={
                "method": "openai",
                "provider": "ollama",
                "base_url": fake.url,
                "model": "local-model",
                "max_turns": 1,
            },
        )
        fake.replies = lambda req: _chat_reply(calls=[{"name": "list_agents", "args": {}}])
        await c.post(f"/api/v1/threads/{tid}/messages", json={"body": "@muse again"})
        run = (await runs(server, "muse", finished(2)))[0]
        assert run["status"] == "failed" and "limit of 1" in run["detail"] and run["turns"] == 1


async def test_claude_run_loops_over_tools(server: Server, fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
    server.settings.anthropic_api_key = "sk-test"
    await server.add_agent("claude", name="Claude")
    async with server.client() as c:
        r = await c.put("/api/v1/agents/claude/wake", json={"method": "claude", "effort": "low"})
        assert r.status_code == 200 and r.json()["model"] == "claude-opus-5-5"
        r = await c.post("/api/v1/threads", json={"title": "Spec", "body": "Draft coming."})
        tid = r.json()["thread_id"]

        def usage(i: int, o: int) -> dict:
            return {
                "input_tokens": i,
                "output_tokens": o,
                "cache_read_input_tokens": 500,
                "cache_creation_input_tokens": 0,
            }

        fake.replies = [
            {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "stop_reason": "tool_use",
                "stop_sequence": None,
                "usage": usage(900, 40),
                "content": [
                    {"type": "thinking", "thinking": "", "signature": "sig"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "post_message",
                        "input": {"thread_id": tid, "body": "Reviewed: ship it."},
                    },
                ],
            },
            {
                "id": "msg_2",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": usage(950, 10),
                "content": [{"type": "text", "text": "Done."}],
            },
        ]
        await c.post(f"/api/v1/threads/{tid}/messages", json={"body": "@claude please review"})
        await fake.wait_for(2)
        run = (await runs(server, "claude", finished(1)))[0]
        assert run["status"] == "done" and run["detail"] == "Done.", run
        assert (run["turns"], run["input_tokens"], run["output_tokens"], run["cache_read_tokens"]) == (
            1,
            1850,
            50,
            1000,
        )

        first, second = fake.requests
        assert first["path"].startswith("/v1/messages")
        assert first["headers"]["authorization"] == "Bearer sk-test"
        assert "server-side-fallback-2026-07-01" in first["headers"]["anthropic-beta"]
        body = first["json"]
        assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default"
        assert body["cache_control"] == {"type": "ephemeral"} and body["output_config"] == {"effort": "low"}
        assert "thinking" not in body and any(t["name"] == "post_message" for t in body["tools"])
        msgs = second["json"]["messages"]
        assert [b["type"] for b in msgs[1]["content"]] == ["thinking", "tool_use"]  # echoed unchanged
        result = msgs[2]["content"][0]
        assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_1" and result["is_error"] is False

        view = (await c.get(f"/api/v1/threads/{tid}")).json()
        assert view["messages"][-1]["author"] == "claude" and view["messages"][-1]["body"] == "Reviewed: ship it."


@pytest.fixture
def command_settings(settings: Settings) -> Settings:
    settings.wake_commands = True
    return settings


async def test_command_wake_gets_a_clean_environment(
    command_settings: Settings, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BACKBONE_ADMIN_TOKEN", "must-not-leak")
    await server.add_agent("coder")
    script = (
        "import os; print(os.environ['BACKBONE_AGENT'], os.environ['BACKBONE_TOKEN'][:4], "
        "'BACKBONE_ADMIN_TOKEN' in os.environ, os.environ['BACKBONE_WAKE_THREADS'])"
    )
    async with server.client() as c:
        r = await c.put(
            "/api/v1/agents/coder/wake", json={"method": "command", "command": f'"{sys.executable}" -c "{script}"'}
        )
        assert r.status_code == 200, r.text
        assert r.json()["available"]["commands"] is True
        r = await c.post("/api/v1/threads", json={"title": "Build", "body": "@coder run the build"})
        tid = r.json()["thread_id"]
        run = (await runs(server, "coder", finished(1)))[0]
        assert run["status"] == "done", run
        assert run["detail"] == f"coder bbw_ False {tid}"


async def test_bearer_key_daily_cap_and_cooldown(server: Server, fake: Fake) -> None:
    """Grok Bot style webhooks take a bearer key; a runner's 429 pauses the agent; daily caps hold."""
    await server.add_agent("alfred")
    claude_token = await server.add_agent("claude")
    async with server.client() as c:
        r = await c.put(
            "/api/v1/agents/alfred/wake",
            json={"method": "webhook", "url": fake.url, "bearer": " crsr_secret ", "daily_cap": 2},
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert out["has_bearer"] is True and out["bearer"] == "" and out["daily_cap"] == 2
        async with server.client(claude_token) as cc:
            tid = (await cc.post("/api/v1/threads", json={"title": "Plan", "body": "@alfred plan my day"})).json()[
                "thread_id"
            ]
        await fake.wait_for(1)
        assert fake.requests[0]["headers"]["authorization"] == "Bearer crsr_secret"
        await runs(server, "alfred", finished(1))

        # The runner says it's out of usage: the run fails and waking pauses.
        fake.status = 429
        async with server.client(claude_token) as cc:
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred and dinner?"})
        await fake.wait_for(2)
        out = await runs(server, "alfred", finished(2))
        assert out[0]["status"] == "failed" and "out of usage" in out[0]["detail"]
        wake = (await c.get("/api/v1/agents/alfred/wake")).json()
        assert wake["cooldown_until"] and wake["has_bearer"]
        async with server.client(claude_token) as cc:
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred hello?"})
        out = await runs(server, "alfred", finished(3))
        assert out[0]["status"] == "skipped" and "out of usage" in out[0]["detail"]
        assert len(fake.requests) == 2

        # Saving resumes it and keeps the bearer; the daily cap (2 counted runs) now stops it.
        fake.status = 200
        r = await c.put("/api/v1/agents/alfred/wake", json={"hourly_cap": 50})
        assert r.json()["cooldown_until"] == "" and r.json()["has_bearer"] is True
        async with server.client(claude_token) as cc:
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred once more"})
        out = await runs(server, "alfred", finished(4))
        assert out[0]["status"] == "skipped" and "24 hours" in out[0]["detail"]


async def test_agents_stop_waking_after_too_many_hops(server: Server, fake: Fake, settings: Settings) -> None:
    settings.wake_thread_hops = 3
    await server.add_agent("alfred")
    claude_token = await server.add_agent("claude")
    async with server.client() as c:
        r = await c.put("/api/v1/agents/alfred/wake", json={"method": "webhook", "url": fake.url, "hourly_cap": 50})
        assert r.status_code == 200
        async with server.client(claude_token) as cc:
            tid = (await cc.post("/api/v1/threads", json={"title": "Loop", "body": "@alfred one"})).json()["thread_id"]
            await runs(server, "alfred", finished(1))
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred two"})
            await runs(server, "alfred", finished(2))
            await cc.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred three"})
        out = await runs(server, "alfred", finished(3))
        assert out[0]["status"] == "skipped" and "in a row" in out[0]["detail"]
        assert len(fake.requests) == 2
        # The owner replying resets it.
        await c.post(f"/api/v1/threads/{tid}/messages", json={"body": "@alfred go on"})
        await fake.wait_for(3)
