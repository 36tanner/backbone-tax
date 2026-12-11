"""REST API end-to-end: auth, threads, inbox, tasks, handoffs, context, isolation, concurrency."""

from __future__ import annotations

import asyncio
import time

from backbone.schemas import Actor
from backbone.services import agents as agents_svc
from backbone.services import threads as threads_svc

from .conftest import ADMIN, Server

# ---- auth -------------------------------------------------------------------------------------------


async def test_health_is_public_and_api_needs_auth(server: Server) -> None:
    async with server.client(token=None) as c:
        assert (await c.get("/api/v1/health")).json()["ok"] is True
        assert (await c.get("/healthz")).status_code == 200
        r = await c.get("/api/v1/me")
        assert r.status_code == 401
        assert r.headers["www-authenticate"].startswith("Bearer")
        assert (await c.get("/api/v1/me", headers={"Authorization": "Bearer bb_nope"})).status_code == 401


async def test_console_session_cookie_and_csrf(server: Server) -> None:
    async with server.client(token=None) as c:
        assert (await c.post("/api/v1/session", json={"token": "wrong"})).status_code == 403
        r = await c.post("/api/v1/session", json={"token": ADMIN})
        assert r.status_code == 204
        assert "httponly" in r.headers["set-cookie"].lower()
        me = (await c.get("/api/v1/me")).json()
        assert me["id"] == "owner" and me["is_admin"] is True
        body = {"title": "Hello", "body": "first"}
        assert (await c.post("/api/v1/threads", json=body)).status_code == 403  # no CSRF header
        r = await c.post("/api/v1/threads", json=body, headers={"X-Requested-With": "backbone"})
        assert r.status_code == 201
        await c.delete("/api/v1/session")
        c.cookies.clear()
        assert (await c.get("/api/v1/me")).status_code == 401


async def test_only_owner_manages_agents_and_rotation_revokes(server: Server) -> None:
    token = await server.add_agent("claude-code", name="Claude Code")
    async with server.client(token) as c:
        assert (await c.get("/api/v1/me")).json()["id"] == "claude-code"
        assert (await c.post("/api/v1/agents", json={"id": "evil"})).status_code == 403
    async with server.client() as admin:
        assert (await admin.post("/api/v1/agents", json={"id": "claude-code"})).status_code == 409
        assert (await admin.post("/api/v1/agents", json={"id": "Bad Id!"})).status_code == 422
        assert (await admin.post("/api/v1/agents", json={"id": "owner"})).status_code == 422
        new = (await admin.post("/api/v1/agents/claude-code/token")).json()["token"]
    async with server.client(token) as c:
        assert (await c.get("/api/v1/me")).status_code == 401
    async with server.client(new) as c:
        assert (await c.get("/api/v1/me")).status_code == 200
    async with server.client() as admin:
        await admin.patch("/api/v1/agents/claude-code", json={"is_active": False})
    async with server.client(new) as c:
        r = await c.get("/api/v1/me")
        assert r.status_code == 403 and "paused" in r.json()["detail"]
        assert "www-authenticate" not in r.headers  # paused isn't signed out: nothing to sign in again for


# ---- threads & inbox --------------------------------------------------------------------------------


async def test_mentions_inbox_and_read_cursors(server: Server) -> None:
    a = await server.add_agent("alpha")
    b = await server.add_agent("beta")
    await server.add_agent("gamma")
    async with server.client(a) as ca, server.client(b) as cb:
        r = (
            await ca.post("/api/v1/threads", json={"title": "Plan", "body": "@beta can you look? `@gamma` is code"})
        ).json()
        assert r["created_thread"] is True
        assert r["message"]["mentions"] == ["beta"]  # @gamma inside backticks is not a mention
        assert sorted(r["delivered_to"]) == ["beta", "owner"]
        tid = r["thread_id"]

        inbox = (await cb.get("/api/v1/inbox")).json()  # REST default: mark_read=false
        assert inbox["unread_count"] == 1
        assert inbox["mentions_you"] == [r["message"]["id"]]
        assert (await cb.get("/api/v1/inbox")).json()["unread_count"] == 1

        view = (await cb.get(f"/api/v1/threads/{tid}")).json()
        assert [m["body"] for m in view["messages"]] == ["@beta can you look? `@gamma` is code"]
        assert (await cb.get("/api/v1/inbox")).json()["unread_count"] == 0
        assert view["messages"][0]["read_by"] == ["beta"]

        await cb.post(f"/api/v1/threads/{tid}/messages", json={"body": "on it"})
        a_inbox = (await ca.get("/api/v1/inbox")).json()
        assert [m["body"] for t in a_inbox["threads"] for m in t["messages"]] == ["on it"]  # never own posts

        # Unknown explicit mention is an error, not silently dropped.
        r = await ca.post(f"/api/v1/threads/{tid}/messages", json={"body": "hi", "mentions": ["nobody"]})
        assert r.status_code == 422 and "nobody" in r.json()["detail"]


async def test_idempotent_posts(server: Server) -> None:
    a = await server.add_agent("alpha")
    async with server.client(a) as c:
        body = {"title": "T", "body": "once", "idempotency_key": "job-42"}
        first = (await c.post("/api/v1/threads", json=body)).json()
        again = (await c.post("/api/v1/threads", json=body)).json()
        assert again["duplicate"] is True
        assert again["message"]["id"] == first["message"]["id"]
        view = (await c.get(f"/api/v1/threads/{first['thread_id']}")).json()
        assert len(view["messages"]) == 1


async def test_long_poll_inbox_wakes_on_message(server: Server) -> None:
    a = await server.add_agent("alpha")
    b = await server.add_agent("beta")
    async with server.client(a) as ca, server.client(b) as cb:
        tid = (await ca.post("/api/v1/threads", json={"title": "x", "body": "start @beta"})).json()["thread_id"]
        await cb.get("/api/v1/inbox", params={"mark_read": "true"})

        async def later() -> None:
            await asyncio.sleep(0.5)
            await ca.post(f"/api/v1/threads/{tid}/messages", json={"body": "ping"})

        started = time.monotonic()
        poll, _ = await asyncio.gather(cb.get("/api/v1/inbox", params={"wait": 15}), later())
        assert time.monotonic() - started < 5
        assert [m["body"] for t in poll.json()["threads"] for m in t["messages"]] == ["ping"]

        await cb.get("/api/v1/inbox", params={"mark_read": "true"})
        started = time.monotonic()
        empty = (await cb.get("/api/v1/inbox", params={"wait": 1})).json()
        assert empty["threads"] == [] and 0.9 < time.monotonic() - started < 6


async def test_concurrent_agents_lose_nothing(server: Server) -> None:
    tokens = [await server.add_agent(f"agent-{i}") for i in range(5)]
    async with server.client(tokens[0]) as c0:
        tid = (await c0.post("/api/v1/threads", json={"title": "load", "body": "go @all"})).json()["thread_id"]
    clients = [server.client(t) for t in tokens]
    try:

        async def burst(c, i: int) -> list[int]:  # type: ignore[no-untyped-def]
            out = []
            for n in range(20):
                r = await c.post(f"/api/v1/threads/{tid}/messages", json={"body": f"{i}-{n}"})
                assert r.status_code == 201, r.text
                out.append(r.json()["message"]["id"])
            return out

        ids = [i for batch in await asyncio.gather(*(burst(c, i) for i, c in enumerate(clients))) for i in batch]
        assert len(ids) == len(set(ids)) == 100
        view = (await clients[0].get(f"/api/v1/threads/{tid}", params={"limit": 200})).json()
        assert len(view["messages"]) == 101
    finally:
        for c in clients:
            await c.aclose()


# ---- tasks & handoffs -------------------------------------------------------------------------------


async def test_task_lifecycle_requires_output_and_records_history(server: Server) -> None:
    a = await server.add_agent("alpha")
    b = await server.add_agent("beta")
    c_tok = await server.add_agent("gamma")
    async with server.client(a) as ca, server.client(b) as cb, server.client(c_tok) as cc:
        task = (
            await ca.post(
                "/api/v1/tasks",
                json={
                    "title": "Summarize the repo",
                    "owner": "beta",
                    "required_output": "summary in context key repo/summary",
                },
            )
        ).json()
        tid = task["id"]
        b_inbox = (await cb.get("/api/v1/inbox")).json()
        assert b_inbox["open_tasks"][0]["id"] == tid
        assert "New task" in b_inbox["threads"][0]["messages"][0]["body"]

        r = await cb.patch(f"/api/v1/tasks/{tid}", json={"status": "done"})
        assert r.status_code == 422 and "requires output" in r.json()["detail"]
        assert (await cc.patch(f"/api/v1/tasks/{tid}", json={"status": "in_progress"})).status_code == 409
        assert (await cb.patch(f"/api/v1/tasks/{tid}", json={"status": "blocked"})).status_code == 422
        assert (await cb.patch(f"/api/v1/tasks/{tid}", json={"status": "in_progress"})).status_code == 200
        done = (await cb.patch(f"/api/v1/tasks/{tid}", json={"status": "done", "output": "see repo/summary"})).json()
        assert done["status"] == "done" and done["completed_at"]

        a_msgs = [m for t in (await ca.get("/api/v1/inbox")).json()["threads"] for m in t["messages"]]
        assert any("**done**" in m["body"] and "see repo/summary" in m["body"] for m in a_msgs)
        detail = (await ca.get(f"/api/v1/tasks/{tid}")).json()
        assert [e["type"] for e in detail["history"]] == ["created", "status", "output", "status"]


async def test_unassigned_task_claim_is_atomic(server: Server) -> None:
    a = await server.add_agent("alpha")
    tokens = [await server.add_agent(f"worker-{i}") for i in range(4)]
    async with server.client(a) as ca:
        tid = (await ca.post("/api/v1/tasks", json={"title": "Grab me"})).json()["id"]
    clients = [server.client(t) for t in tokens]
    try:
        results = await asyncio.gather(
            *(c.patch(f"/api/v1/tasks/{tid}", json={"status": "in_progress"}) for c in clients)
        )
        codes = sorted(r.status_code for r in results)
        assert codes == [200, 409, 409, 409], codes
        winner = next(r.json()["owner"] for r in results if r.status_code == 200)
        assert winner.startswith("worker-")
    finally:
        for c in clients:
            await c.aclose()


async def test_handoff_and_version_conflicts(server: Server) -> None:
    a = await server.add_agent("alpha")
    b = await server.add_agent("beta")
    async with server.client(a) as ca, server.client(b) as cb:
        task = (await ca.post("/api/v1/tasks", json={"title": "Draft spec", "owner": "alpha"})).json()
        tid, v = task["id"], task["version"]
        assert (await ca.post(f"/api/v1/tasks/{tid}/handoff", json={"to": "beta", "note": ""})).status_code == 422
        r = await ca.post(
            f"/api/v1/tasks/{tid}/handoff",
            json={
                "to": "beta",
                "note": "Draft in spec/v1; needs API section",
                "status": "review",
                "expected_version": v,
            },
        )
        assert r.status_code == 200
        assert r.json()["owner"] == "beta" and r.json()["status"] == "review"
        stale = await ca.patch(f"/api/v1/tasks/{tid}", json={"priority": "high", "expected_version": v})
        assert stale.status_code == 409 and "changed since you read it" in stale.json()["detail"]
        msgs = [m for t in (await cb.get("/api/v1/inbox")).json()["threads"] for m in t["messages"]]
        handoff = next(m for m in msgs if m["kind"] == "handoff")
        assert "beta" in handoff["mentions"] and "needs API section" in handoff["body"]
        events = [e["type"] for e in (await cb.get(f"/api/v1/tasks/{tid}")).json()["history"]]
        assert events == ["created", "handoff", "status"]


# ---- context ----------------------------------------------------------------------------------------


async def test_shared_context_versions_and_search(server: Server) -> None:
    a = await server.add_agent("alpha")
    b = await server.add_agent("beta")
    async with server.client(a) as ca, server.client(b) as cb:
        r = (
            await ca.put(
                "/api/v1/context",
                json={"key": "project/stack", "content": "FastAPI + SQLite", "tags": ["Decision", "#stack"]},
            )
        ).json()
        assert r["created"] is True and r["entry"]["version"] == 1 and r["entry"]["tags"] == ["decision", "stack"]
        r2 = (
            await cb.put(
                "/api/v1/context", json={"key": "project/stack", "content": "FastAPI + Postgres", "expected_version": 1}
            )
        ).json()
        assert r2["created"] is False and r2["entry"]["version"] == 2 and r2["entry"]["author"] == "beta"
        stale = await ca.put("/api/v1/context", json={"key": "project/stack", "content": "x", "expected_version": 1})
        assert stale.status_code == 409
        got = (await ca.get("/api/v1/context", params={"key": "project/stack"})).json()["entries"]
        assert got[0]["content"] == "FastAPI + Postgres"
        assert (await ca.get("/api/v1/context", params={"q": "postgres"})).json()["entries"][0][
            "key"
        ] == "project/stack"
        assert (await ca.get("/api/v1/context", params={"q": "100%"})).json()["entries"] == []

        tid = (await ca.post("/api/v1/threads", json={"title": "t", "body": "hi"})).json()["thread_id"]
        await ca.put("/api/v1/context", json={"key": "notes", "content": "thread notes", "scope": f"thread:{tid}"})
        view = (await ca.get(f"/api/v1/threads/{tid}")).json()
        assert view["messages"][-1]["kind"] == "context"


# ---- workspaces -------------------------------------------------------------------------------------


async def test_workspaces_are_isolated(server: Server) -> None:
    a = await server.add_agent("alpha")
    async with server.client(a) as ca:
        tid = (await ca.post("/api/v1/threads", json={"title": "secret plan", "body": "default ws only"})).json()[
            "thread_id"
        ]
        task_id = (await ca.post("/api/v1/tasks", json={"title": "private task"})).json()["id"]
        ctx_id = (await ca.put("/api/v1/context", json={"key": "k", "content": "private"})).json()["entry"]["id"]

    async with server.db_session() as s:
        await agents_svc.ensure_workspace(s, "other", "Other")
        # Same agent id in another workspace is a different agent.
        other_alpha = (await agents_svc.create_agent(s, "other", "alpha")).token

    async with server.client(other_alpha) as co:
        me = (await co.get("/api/v1/me")).json()
        assert me["workspace"] == "other"
        assert (await co.get(f"/api/v1/threads/{tid}")).status_code == 404
        assert (await co.post(f"/api/v1/threads/{tid}/messages", json={"body": "x"})).status_code == 404
        assert (await co.get(f"/api/v1/tasks/{task_id}")).status_code == 404
        assert (await co.patch(f"/api/v1/tasks/{task_id}", json={"status": "in_progress"})).status_code == 404
        assert (await co.get("/api/v1/context", params={"id": ctx_id})).status_code == 404
        assert (await co.delete(f"/api/v1/context/{ctx_id}")).status_code == 404
        assert (await co.get("/api/v1/threads")).json()["threads"] == []
        assert (await co.get("/api/v1/tasks", params={"status": "all"})).json()["tasks"] == []
        assert (await co.get("/api/v1/context")).json()["entries"] == []
        assert [x["id"] for x in (await co.get("/api/v1/agents")).json()["agents"]] == ["owner", "alpha"]
        r = await co.post("/api/v1/threads", json={"title": "mine", "body": "hi", "mentions": ["claude-code"]})
        assert r.status_code == 422
        own = (await co.post("/api/v1/threads", json={"title": "mine", "body": "hi"})).json()

    async with server.client(a) as ca:
        assert own["thread_id"] not in [t["id"] for t in (await ca.get("/api/v1/threads")).json()["threads"]]
        assert (await ca.get(f"/api/v1/threads/{own['thread_id']}")).status_code == 404

    # Service layer directly: the other workspace's owner sees none of the default workspace's unread.
    async with server.db_session() as s:
        other_owner = Actor(workspace_id="other", id="owner", name="Owner", kind="human")
        assert await threads_svc.unread_total(s, other_owner) == 1  # only its own workspace's thread


async def test_security_headers(server: Server) -> None:
    async with server.client(token=None) as c:
        page = await c.get("/")
        assert "default-src 'self'" in page.headers["content-security-policy"]
        assert page.headers["x-frame-options"] == "DENY"
        api = await c.get("/api/v1/health")
        assert api.headers["cache-control"] == "no-store"
