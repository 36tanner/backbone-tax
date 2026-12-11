"""Accounts: sign-up and sign-in, modes owned per account and air-gapped across accounts, the account's
own provider keys, the public-URL guard for its wake-ups, deletion, and the server owner's controls."""

from __future__ import annotations

from typing import Any

import httpx2
import pytest
from sqlalchemy import func, select

from backbone.config import Settings
from backbone.db.models import Agent, ContextEntry, Message, Task, Thread, User, Workspace
from backbone.limits import Limiter
from backbone.net import check_public_url
from backbone.services import accounts as accounts_svc
from backbone.services.errors import Invalid

from .conftest import Server

CSRF = {"X-Requested-With": "backbone"}
PASSWORD = "correct horse battery"


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.signups = "open"
    return settings


def browser(server: Server) -> httpx2.AsyncClient:
    """A console session: cookies, no bearer token."""
    return httpx2.AsyncClient(base_url=server.url, headers=CSRF, timeout=90)


async def sign_up(c: httpx2.AsyncClient, email: str, **extra: Any) -> dict[str, Any]:
    r = await c.post("/api/v1/accounts", json={"email": email, "password": PASSWORD, **extra})
    assert r.status_code == 201, r.text
    return r.json()


async def test_accounts_own_their_modes_and_nothing_else(server: Server) -> None:
    async with server.client(token=None) as anon:
        info = (await anon.get("/api/v1/session")).json()
        assert info["accounts"] is True and info["signups"] == "open"

    async with browser(server) as a, browser(server) as b, server.client() as admin:
        a_out = await sign_up(a, "Ada@Example.com", name="Ada")
        b_out = await sign_up(b, "bo@example.com")
        me = (await a.get("/api/v1/me")).json()
        assert me["account"] == {"id": a_out["id"], "email": "ada@example.com", "name": "Ada"}
        assert me["operator"] is False and me["signups"] is None
        assert me["workspace"] == a_out["mode"] != "default"
        assert [m["id"] for m in (await a.get("/api/v1/workspaces")).json()["workspaces"]] == [a_out["mode"]]

        # Someone else's mode answers exactly like one that doesn't exist, both ways.
        for client, other in [(a, "default"), (a, b_out["mode"]), (admin, a_out["mode"])]:
            r = await client.get("/api/v1/threads", headers={"X-Backbone-Workspace": other})
            assert r.status_code == 404, (other, r.text)
        assert [m["id"] for m in (await admin.get("/api/v1/workspaces")).json()["workspaces"]] == ["default"]
        assert (await admin.get("/api/v1/me")).json()["operator"] is True

        r = await a.post("/api/v1/threads", json={"title": "Ada's plan", "body": "Private."})
        assert r.status_code == 201, r.text
        assert (await b.get("/api/v1/threads")).json()["threads"] == []
        assert (await admin.get("/api/v1/threads")).json()["threads"] == []

        r = await a.post("/api/v1/agents", json={"id": "claude"})
        assert r.status_code == 201, r.text
        async with server.client(r.json()["token"]) as agent:
            assert [t["title"] for t in (await agent.get("/api/v1/threads")).json()["threads"]] == ["Ada's plan"]

        # No reaching into someone else's mode: not to rename it, pause it or bridge to it.
        assert (await a.patch(f"/api/v1/workspaces/{b_out['mode']}", json={"name": "Mine"})).status_code == 404
        for target in (b_out["mode"], "default"):
            r = await a.patch(f"/api/v1/workspaces/{a_out['mode']}", json={"reads_from": [target]})
            assert r.status_code == 404, r.text
        r = await a.post("/api/v1/pause", json={"paused": True})
        assert [m["paused"] for m in r.json()["workspaces"]] == [True]
        assert [m["paused"] for m in (await b.get("/api/v1/workspaces")).json()["workspaces"]] == [False]
        assert [m["paused"] for m in (await admin.get("/api/v1/workspaces")).json()["workspaces"]] == [False]
        await a.post("/api/v1/pause", json={"paused": False})

        # An account's new modes get ids nobody else can collide with, up to the account limit.
        r = await a.post("/api/v1/workspaces", json={"name": "Work", "kind": "work"})
        assert r.status_code == 201, r.text
        assert r.json()["id"].startswith("work-")
        r = await a.patch(f"/api/v1/workspaces/{a_out['mode']}", json={"reads_from": [r.json()["id"]]})
        assert r.status_code == 200, r.text  # bridging between your own modes still works
        await a.post("/api/v1/workspaces", json={"name": "Side", "kind": "work"})
        r = await a.post("/api/v1/workspaces", json={"name": "One more", "kind": "work"})
        assert r.status_code == 422 and "3 modes" in r.json()["detail"]

        r = await b.post("/api/v1/accounts", json={"email": "ada@example.com", "password": PASSWORD})
        assert r.status_code == 409


async def test_sign_in_password_change_and_sessions(server: Server) -> None:
    async with browser(server) as a, browser(server) as other:
        await sign_up(a, "ada@example.com")
        r = await other.post("/api/v1/session", json={"email": "ada@example.com", "password": "wrong password!"})
        assert r.status_code == 403
        r = await other.post("/api/v1/session", json={"email": "ADA@example.com ", "password": PASSWORD})
        assert r.status_code == 204, r.text
        assert (await other.get("/api/v1/me")).status_code == 200

        r = await a.post("/api/v1/account/password", json={"current": "nope", "new": "a much better one"})
        assert r.status_code == 422
        r = await a.post("/api/v1/account/password", json={"current": PASSWORD, "new": "short"})
        assert r.status_code == 422
        r = await a.post("/api/v1/account/password", json={"current": PASSWORD, "new": "a much better one"})
        assert r.status_code == 204, r.text
        assert (await a.get("/api/v1/me")).status_code == 200  # this session got a fresh cookie
        assert (await other.get("/api/v1/me")).status_code == 401  # every other one is gone

        assert (await a.post("/api/v1/account/sign-out-everywhere")).status_code == 204
        assert (await a.get("/api/v1/me")).status_code == 200
        # The admin token has no account settings.
        async with server.client() as admin:
            assert (await admin.get("/api/v1/account")).status_code == 403


async def test_sign_up_policies_and_invites(server: Server) -> None:
    server.settings.signups = "closed"
    async with browser(server) as c:
        r = await c.post("/api/v1/accounts", json={"email": "x@example.com", "password": PASSWORD})
        assert r.status_code == 403
    server.settings.signups = "invite"
    async with server.client() as admin, browser(server) as c:
        r = await c.post("/api/v1/accounts", json={"email": "x@example.com", "password": PASSWORD})
        assert r.status_code == 403 and "invite" in r.json()["detail"]
        r = await admin.post("/api/v1/admin/invites", json={"email": "kim@example.com"})
        assert r.status_code == 201, r.text
        code = r.json()["code"]
        assert r.json()["link"].endswith(f"/#join/{code}")
        r = await c.post("/api/v1/accounts", json={"email": "x@example.com", "password": PASSWORD, "invite": code})
        assert r.status_code == 403 and "different email" in r.json()["detail"]
        r = await c.post("/api/v1/accounts", json={"email": "kim@example.com", "password": PASSWORD, "invite": code})
        assert r.status_code == 201, r.text
        r = await c.post("/api/v1/accounts", json={"email": "lee@example.com", "password": PASSWORD, "invite": code})
        assert r.status_code == 403  # used up
        # Accounts can't hand out invites or see each other.
        assert (await c.post("/api/v1/admin/invites", json={})).status_code == 403
        assert (await c.get("/api/v1/admin/accounts")).status_code == 403
        listed = (await admin.get("/api/v1/admin/accounts")).json()
        assert [x["email"] for x in listed["accounts"]] == ["kim@example.com"]
        assert listed["accounts"][0]["keys"] is None


async def test_account_keys_and_wake_guards(server: Server) -> None:
    async with browser(server) as a, server.client() as admin:
        out = await sign_up(a, "ada@example.com")
        r = await a.put("/api/v1/account/keys", json={"anthropic": "sk-ant-secret-123"})
        assert r.json() == {"anthropic": True, "openai": False, "xai": False}
        account = (await a.get("/api/v1/account")).json()
        assert account["keys"]["anthropic"] is True and "sk-ant" not in str(account)
        async with server.db_session() as s:
            stored = (await s.get(User, out["id"])).keys
        assert stored and "sk-ant-secret-123" not in stored

        await a.post("/api/v1/agents", json={"id": "helper"})
        wake = (await a.get("/api/v1/agents/helper/wake")).json()
        assert wake["available"] == {
            "commands": False,
            "anthropic": True,
            "openai": False,
            "xai": False,
            "hosted": True,
        }
        for body, needle in [
            ({"method": "command", "command": "echo hi"}, "accounts can't"),
            ({"method": "webhook", "url": "http://203.0.113.9/hook"}, "https"),
            ({"method": "webhook", "url": "https://localhost/hook"}, "private"),
            ({"method": "webhook", "url": "https://169.254.169.254/latest"}, "private"),
            (
                {"method": "openai", "provider": "ollama", "model": "llama3", "base_url": "https://10.0.0.5/v1"},
                "private",
            ),
        ]:
            r = await a.put("/api/v1/agents/helper/wake", json=body)
            assert r.status_code == 422 and needle in r.json()["detail"], (body, r.text)
        r = await a.put("/api/v1/agents/helper/wake", json={"method": "webhook", "url": "https://93.184.215.14/hook"})
        assert r.status_code == 200, r.text

        # The server owner's own modes keep the server's rules: a local webhook is fine there.
        await admin.post("/api/v1/agents", json={"id": "local"})
        r = await admin.put("/api/v1/agents/local/wake", json={"method": "webhook", "url": "http://127.0.0.1:9/x"})
        assert r.status_code == 200, r.text
        assert (await admin.get("/api/v1/agents/local/wake")).json()["available"]["hosted"] is False

        settings = (await a.get("/api/v1/answers/settings")).json()
        assert settings["available"] is True  # the account's own key counts, not the server's

        r = await a.put("/api/v1/account/keys", json={"anthropic": ""})
        assert r.json()["anthropic"] is False
        assert (await a.get("/api/v1/answers/settings")).json()["available"] is False


async def test_delete_account_takes_everything_with_it(server: Server) -> None:
    async with browser(server) as a:
        out = await sign_up(a, "ada@example.com")
        ws = out["mode"]
        token = (await a.post("/api/v1/agents", json={"id": "claude"})).json()["token"]
        thread = (await a.post("/api/v1/threads", json={"title": "T", "body": "hi @claude"})).json()
        r = await a.post(
            "/api/v1/tasks", json={"title": "Do it", "assignee": "claude", "thread_id": thread["thread_id"]}
        )
        assert r.status_code == 201, r.text
        assert (await a.put("/api/v1/context", json={"content": "note", "key": "k"})).status_code in (200, 201)

        assert (await a.post("/api/v1/account/delete", json={"password": "wrong password"})).status_code == 422
        assert (await a.post("/api/v1/account/delete", json={"password": PASSWORD})).status_code == 204
        assert (await a.get("/api/v1/me")).status_code == 401
    async with server.client(token) as agent:
        assert (await agent.get("/api/v1/threads")).status_code == 401
    async with server.db_session() as s:
        for model in (Workspace, Agent, Thread, Message, Task, ContextEntry):
            col = model.id if model is Workspace else model.workspace_id
            assert await s.scalar(select(func.count()).select_from(model).where(col == ws)) == 0, model
        assert await s.get(User, out["id"]) is None
        assert await s.get(Workspace, "default") is not None


async def test_disabled_account_is_shut_out(server: Server) -> None:
    async with browser(server) as a, server.client() as admin:
        out = await sign_up(a, "ada@example.com")
        token = (await a.post("/api/v1/agents", json={"id": "claude"})).json()["token"]
        r = await admin.patch(f"/api/v1/admin/accounts/{out['id']}", json={"disabled": True})
        assert r.status_code == 204, r.text
        assert (await a.get("/api/v1/me")).status_code == 401
        async with server.client(token) as agent:
            r = await agent.get("/api/v1/threads")
            assert r.status_code == 403 and "paused" in r.json()["detail"]
        r = await a.post("/api/v1/session", json={"email": "ada@example.com", "password": PASSWORD})
        assert r.status_code == 403 and "disabled" in r.json()["detail"]
        await admin.patch(f"/api/v1/admin/accounts/{out['id']}", json={"disabled": False})
        async with server.client(token) as agent:
            assert (await agent.get("/api/v1/threads")).status_code == 200


# ---- pieces -------------------------------------------------------------------------------------------


def test_passwords_hash_and_check() -> None:
    stored = accounts_svc.hash_password(PASSWORD)
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert accounts_svc.check_password(PASSWORD, stored)
    assert not accounts_svc.check_password(PASSWORD + "!", stored)
    assert not accounts_svc.check_password(PASSWORD, "garbage")


async def test_public_url_guard() -> None:
    await check_public_url("https://93.184.215.14/hook", "The URL")
    for url in (
        "http://93.184.215.14/",
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://192.168.1.4/",
        "https://[::ffff:10.0.0.1]/",
    ):
        with pytest.raises(Invalid):
            await check_public_url(url, "The URL")


def test_limiter() -> None:
    lim = Limiter(2, 60)
    assert lim.allow("k") and lim.allow("k") and not lim.allow("k")
    assert lim.blocked("k") and lim.retry_after("k") > 0
    assert lim.allow("other")
    lim.reset("k")
    assert lim.allow("k")
