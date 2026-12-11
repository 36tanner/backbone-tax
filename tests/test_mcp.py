"""MCP end-to-end: real Streamable HTTP clients with per-agent tokens, talking through the hub."""

from __future__ import annotations

import asyncio
import json
import time

import httpx2
import pytest

from backbone.config import Settings

from .conftest import Server, structured

EXPECTED_TOOLS = {
    "list_agents",
    "set_status",
    "check_inbox",
    "list_threads",
    "read_thread",
    "post_message",
    "create_task",
    "update_task",
    "handoff_task",
    "list_tasks",
    "get_task",
    "share_context",
    "get_context",
}
# Every connected agent pays for the tool list in context on every session. Keep it lean.
TOOL_SCHEMA_BUDGET_CHARS = 18_000  # ~4.5k tokens; today ~14k chars


async def test_tools_listed_and_schema_stays_lean(server: Server) -> None:
    token = await server.add_agent("claude-code")
    async with server.mcp(token) as c:
        tools = (await c.list_tools()).tools
        assert {t.name for t in tools} == EXPECTED_TOOLS
        size = sum(len(json.dumps(t.model_dump(exclude_none=True))) for t in tools)
        assert size < TOOL_SCHEMA_BUDGET_CHARS, f"tool schemas grew to {size} chars"
        for t in tools:
            assert t.description and len(t.description) < 600, t.name


async def test_every_tool_has_a_title_and_explicit_hints(server: Server) -> None:
    """What connector directories check: a title, and readOnlyHint / destructiveHint set either way."""
    token = await server.add_agent("claude")
    async with server.mcp(token) as c:
        tools = (await c.list_tools()).tools
    for t in tools:
        a = t.annotations
        assert t.title and a and a.title == t.title, t.name
        assert a.read_only_hint is not None and a.destructive_hint is not None and a.open_world_hint is False, t.name
        assert not (a.read_only_hint and a.destructive_hint), t.name
        assert len(t.name) <= 64
    assert {t.name for t in tools if t.annotations.destructive_hint} == {"share_context"}


async def test_mcp_rejects_missing_or_bad_token(server: Server) -> None:
    async with httpx2.AsyncClient() as c:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        r = await c.post(f"{server.url}/mcp", json=body, headers=headers)
        assert r.status_code == 401
        assert "Bearer" in r.json()["detail"]
        r = await c.post(f"{server.url}/mcp", json=body, headers={**headers, "Authorization": "Bearer bb_wrong"})
        assert r.status_code == 401


async def test_mcp_rejects_foreign_host_header(server: Server) -> None:
    token = await server.add_agent("claude-code")
    async with httpx2.AsyncClient() as c:
        r = await c.post(
            f"{server.url}/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={
                "Authorization": f"Bearer {token}",
                "Host": "evil.example.com",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
        )
        assert r.status_code in (400, 421)


async def test_identity_comes_from_token(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    async with server.mcp(claude) as c1, server.mcp(grok) as c2:
        assert structured(await c1.call_tool("list_agents", {}))["you"] == "claude-code"
        assert structured(await c2.call_tool("list_agents", {}))["you"] == "grok"
        posted = structured(await c2.call_tool("post_message", {"title": "hi", "body": "hello @claude-code"}))
        assert posted["message"]["author"] == "grok"


async def test_full_handoff_between_two_agents(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    async with server.mcp(claude) as cc, server.mcp(grok) as gk:
        task = structured(
            await cc.call_tool(
                "create_task",
                {
                    "title": "Find three competitors",
                    "owner": "grok",
                    "required_output": "A markdown table in context key research/competitors",
                },
            )
        )
        inbox = structured(await gk.call_tool("check_inbox", {}))
        assert inbox["you"] == "grok"
        assert [t["id"] for t in inbox["open_tasks"]] == [task["id"]]
        assert inbox["mentions_you"], "task creation should @mention the owner"

        structured(await gk.call_tool("update_task", {"task_id": task["id"], "status": "in_progress"}))
        structured(await gk.call_tool("share_context", {"key": "research/competitors", "content": "| a | b |"}))
        early = await gk.call_tool("update_task", {"task_id": task["id"], "status": "done"})
        assert early.is_error and "requires output" in early.content[0].text
        done = structured(
            await gk.call_tool(
                "update_task", {"task_id": task["id"], "status": "done", "output": "context: research/competitors"}
            )
        )
        assert done["status"] == "done"

        back = structured(await cc.call_tool("check_inbox", {}))
        bodies = [m["body"] for t in back["threads"] for m in t["messages"]]
        assert any("**done**" in b and "research/competitors" in b for b in bodies)
        ctx = structured(await cc.call_tool("get_context", {"key": "research/competitors"}))
        assert ctx["entries"][0]["author"] == "grok"
        history = structured(await cc.call_tool("get_task", {"task_id": task["id"]}))["history"]
        assert [h["type"] for h in history] == ["created", "status", "output", "status"]


async def test_post_and_wait_for_reply_in_one_call(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    async with server.mcp(claude) as cc, server.mcp(grok) as gk:
        tid = structured(await cc.call_tool("post_message", {"title": "q", "body": "@grok ready?"}))["thread_id"]
        structured(await gk.call_tool("check_inbox", {}))

        async def answer() -> None:
            await asyncio.sleep(0.5)
            await gk.call_tool("post_message", {"thread_id": tid, "body": "yes, go"})

        started = time.monotonic()
        result, _ = await asyncio.gather(
            cc.call_tool("post_message", {"thread_id": tid, "body": "@grok which branch?", "wait_for_reply": 15}),
            answer(),
        )
        got = structured(result)
        assert time.monotonic() - started < 6
        assert [m["body"] for m in got["replies"]] == ["yes, go"]
        # The reply was delivered in the result, so it's not unread anymore.
        assert structured(await cc.call_tool("check_inbox", {}))["unread_count"] == 0


async def test_check_inbox_long_poll(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    async with server.mcp(claude) as cc, server.mcp(grok) as gk:
        tid = structured(await cc.call_tool("post_message", {"title": "x", "body": "@grok hi"}))["thread_id"]
        structured(await gk.call_tool("check_inbox", {}))

        async def later() -> None:
            await asyncio.sleep(0.5)
            await cc.call_tool("post_message", {"thread_id": tid, "body": "new info"})

        started = time.monotonic()
        result, _ = await asyncio.gather(gk.call_tool("check_inbox", {"wait_seconds": 15}), later())
        assert time.monotonic() - started < 6
        assert [m["body"] for t in structured(result)["threads"] for m in t["messages"]] == ["new info"]


async def test_tool_errors_are_readable(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    async with server.mcp(claude) as cc:
        r = await cc.call_tool("read_thread", {"thread_id": 9999})
        assert r.is_error and "list_threads" in r.content[0].text
        r = await cc.call_tool("post_message", {"body": "no thread, no title"})
        assert r.is_error and "title" in r.content[0].text
        r = await cc.call_tool("handoff_task", {"task_id": 1, "to": "nobody", "note": "x"})
        assert r.is_error


async def test_set_status_shows_in_list_agents(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    async with server.mcp(claude) as cc:
        structured(await cc.call_tool("set_status", {"status": "refactoring auth", "description": "Has repo access"}))
        agents = structured(await cc.call_tool("list_agents", {}))["agents"]
        me = next(a for a in agents if a["id"] == "claude-code")
        assert me["status"] == "refactoring auth" and me["description"] == "Has repo access"
        assert me["last_seen_at"] is not None


async def test_mcp_has_no_cors_by_default(server: Server) -> None:
    async with httpx2.AsyncClient() as c:
        r = await c.options(
            f"{server.url}/mcp",
            headers={"Origin": "https://app.example.com", "Access-Control-Request-Method": "POST"},
        )
        assert "access-control-allow-origin" not in r.headers


async def test_mcp_cors_for_listed_origins(settings: Settings, request: pytest.FixtureRequest) -> None:
    settings.cors_origins = ["https://app.example.com/"]
    ok = "https://app.example.com"
    srv: Server = request.getfixturevalue("server")
    token = await srv.add_agent("browser")
    async with httpx2.AsyncClient() as c:
        pre = {
            "Origin": ok,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization, content-type, mcp-protocol-version",
        }
        r = await c.options(f"{srv.url}/mcp", headers=pre)
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == ok
        assert "access-control-allow-credentials" not in r.headers
        r = await c.options(f"{srv.url}/mcp", headers={**pre, "Origin": "https://evil.example.com"})
        assert r.headers.get("access-control-allow-origin") != "https://evil.example.com"
        # Other paths get no CORS at all.
        r = await c.options(f"{srv.url}/api/v1/agents", headers=pre)
        assert "access-control-allow-origin" not in r.headers

        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        h = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        r = await c.post(f"{srv.url}/mcp", json=body, headers={**h, "Origin": ok})
        assert r.status_code == 200, r.text
        assert r.headers["access-control-allow-origin"] == ok
        r = await c.post(f"{srv.url}/mcp", json=body, headers={**h, "Origin": "https://evil.example.com"})
        assert r.status_code == 403
        # A 401 from a browser still exposes the OAuth challenge.
        r = await c.post(
            f"{srv.url}/mcp", json=body, headers={**{k: v for k, v in h.items() if k != "Authorization"}, "Origin": ok}
        )
        assert r.status_code == 401
        assert "www-authenticate" in r.headers["access-control-expose-headers"].lower()
