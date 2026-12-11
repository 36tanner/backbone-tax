"""Modes (Personal, Work): air-gapped workspaces, with an optional one-way read-only bridge for notes."""

from __future__ import annotations

import httpx2

from .conftest import Server
from .test_oauth import REDIRECT, _register, consent, pkce

WORK = {"X-Backbone-Workspace": "work"}


async def _work_mode(server: Server) -> str:
    """Create the Work mode with one agent in it; returns that agent's token."""
    async with server.client() as owner:
        r = await owner.post("/api/v1/workspaces", json={"name": "Work", "kind": "work"})
        assert r.status_code == 201, r.text
        assert r.json()["id"] == "work"
        r = await owner.post("/api/v1/agents", json={"id": "claude-work"}, headers=WORK)
        assert r.status_code == 201, r.text
        return r.json()["token"]


async def test_modes_are_air_gapped(server: Server) -> None:
    personal = await server.add_agent("claude")
    work = await _work_mode(server)
    async with server.client() as owner:
        modes = (await owner.get("/api/v1/workspaces")).json()["workspaces"]
        assert [(m["id"], m["name"], m["kind"]) for m in modes] == [
            ("default", "Personal", "personal"),
            ("work", "Work", "work"),
        ]
        r = await owner.post(
            "/api/v1/threads", json={"title": "Q3 roadmap", "body": "Draft it @claude-work"}, headers=WORK
        )
        assert r.status_code == 201, r.text
        # Mentioning someone from the other mode is an error, not a leak.
        r = await owner.post(
            "/api/v1/threads", json={"title": "x", "body": "hi @claude", "mentions": ["claude"]}, headers=WORK
        )
        assert r.status_code == 422
        assert "claude" in r.json()["detail"]
        assert [t["title"] for t in (await owner.get("/api/v1/threads")).json()["threads"]] == []
        me = (await owner.get("/api/v1/me", headers=WORK)).json()
        assert me["mode"] == {"id": "work", "name": "Work", "kind": "work", "paused": False}
        assert (await owner.get("/api/v1/threads", headers={"X-Backbone-Workspace": "nope"})).status_code == 404

    async with server.client(personal) as c:
        assert (await c.get("/api/v1/threads")).json()["threads"] == []
        # An agent's mode comes from its token; asking for another mode changes nothing.
        assert (await c.get("/api/v1/threads", headers=WORK)).json()["threads"] == []
        assert {a["id"] for a in (await c.get("/api/v1/agents")).json()["agents"]} == {"owner", "claude"}
    async with server.client(work) as c:
        assert [t["title"] for t in (await c.get("/api/v1/threads")).json()["threads"]] == ["Q3 roadmap"]
        assert {a["id"] for a in (await c.get("/api/v1/agents")).json()["agents"]} == {"owner", "claude-work"}


async def test_bridge_is_one_way_read_only_and_global_only(server: Server) -> None:
    personal = await server.add_agent("claude")
    work = await _work_mode(server)
    async with server.client(personal) as c:
        r = await c.put(
            "/api/v1/context",
            json={"key": "decision/tone", "content": "Short answers, no fluff.", "tags": ["decision"]},
        )
        assert r.status_code in (200, 201), r.text
        decision_id = r.json()["entry"]["id"]
        t = (await c.post("/api/v1/threads", json={"title": "Trip", "body": "Plan the trip"})).json()
        await c.put(
            "/api/v1/context", json={"key": "trip/plan", "content": "Lisbon", "scope": f"thread:{t['thread_id']}"}
        )

    async with server.client(work) as c:
        assert (await c.get("/api/v1/context", params={"tag": "decision"})).json()["entries"] == []

    async with server.client() as owner:
        r = await owner.patch("/api/v1/workspaces/work", json={"reads_from": ["default"]})
        assert r.json()["reads_from"] == ["default"]
        assert (await owner.patch("/api/v1/workspaces/work", json={"reads_from": ["work"]})).status_code == 422

    async with server.client(work) as c:
        entries = (await c.get("/api/v1/context")).json()["entries"]
        assert [(e["key"], e["from_mode"]) for e in entries] == [("decision/tone", "Personal")]  # not the thread note
        assert (await c.get("/api/v1/context", params={"id": decision_id})).json()["entries"][0][
            "from_mode"
        ] == "Personal"
        assert (await c.delete(f"/api/v1/context/{decision_id}")).status_code == 404  # read-only from here
        # Writing the same key makes Work's own entry; Personal's is untouched.
        await c.put(
            "/api/v1/context", json={"key": "decision/tone", "content": "Formal at work.", "tags": ["decision"]}
        )

    async with server.client(personal) as c:
        mine = (await c.get("/api/v1/context", params={"key": "decision/tone"})).json()["entries"]
        assert [(e["content"], e["from_mode"]) for e in mine] == [("Short answers, no fluff.", None)]  # one-way

    async with server.client() as owner:
        await owner.patch("/api/v1/workspaces/work", json={"reads_from": []})
    async with server.client(work) as c:
        keys = [(e["key"], e["from_mode"]) for e in (await c.get("/api/v1/context")).json()["entries"]]
        assert keys == [("decision/tone", None)]  # air gap again


async def test_an_app_signs_into_the_mode_you_pick(server: Server) -> None:
    await _work_mode(server)
    async with httpx2.AsyncClient(base_url=server.url) as c:
        client = await _register(c, client_name="Claude")
        verifier, challenge = pkce()
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
        }
        url = f"{server.url}/authorize?{httpx2.QueryParams(q)}"
        async with httpx2.AsyncClient() as browser:
            ticket = (await browser.get(url)).headers["location"].removeprefix("/#/connect/")
        async with server.client() as owner:
            r = await owner.post(
                "/api/v1/oauth/approve", json={"ticket": ticket, "agent_id": "claude", "create": True}, headers=WORK
            )
            assert r.status_code == 200, r.text
        code = httpx2.URL(r.json()["redirect_to"]).params["code"]
        form = {"grant_type": "authorization_code", "client_id": client["client_id"], "redirect_uri": REDIRECT}
        tokens = (await c.post("/token", data={**form, "code": code, "code_verifier": verifier})).json()
        me = (await c.get("/api/v1/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})).json()
        assert (me["id"], me["workspace"]) == ("claude", "work")
    async with server.client() as owner:
        assert (await owner.get("/api/v1/oauth/connections")).json()["connections"] == []  # Personal has none
        work_conns = (await owner.get("/api/v1/oauth/connections", headers=WORK)).json()["connections"]
        assert [c["agent"] for c in work_conns] == ["claude"]


async def test_consent_helper_still_defaults_to_personal(server: Server) -> None:
    """Without a mode header, approving signs the app into Personal (the original behaviour)."""
    await server.add_agent("grok")
    async with httpx2.AsyncClient(base_url=server.url) as c:
        client = await _register(c)
        _, challenge = pkce()
        q = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": REDIRECT,
            "code_challenge": challenge,
        }
        back = await consent(server, f"{server.url}/authorize?{httpx2.QueryParams(q)}", {"agent_id": "grok"})
        assert "code" in back


async def test_pause_a_mode_or_everything(server: Server) -> None:
    personal = await server.add_agent("claude")
    work = await _work_mode(server)
    async with server.client() as owner:
        r = await owner.patch("/api/v1/workspaces/work", json={"paused": True})
        assert r.json()["paused"] is True
        assert (await owner.get("/api/v1/me", headers=WORK)).json()["mode"]["paused"] is True
        # The owner can still look around a paused mode.
        assert (await owner.get("/api/v1/threads", headers=WORK)).status_code == 200
    async with server.client(work) as c:
        r = await c.get("/api/v1/threads")
        assert r.status_code == 403 and "paused" in r.json()["detail"]
        r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r.status_code == 403
    async with server.client(personal) as c:
        assert (await c.get("/api/v1/threads")).status_code == 200  # only Work is paused

    async with server.client() as owner:
        modes = (await owner.post("/api/v1/pause", json={"paused": True})).json()["workspaces"]
        assert all(m["paused"] for m in modes)
    async with server.client(personal) as c:
        assert (await c.get("/api/v1/threads")).status_code == 403
    async with server.client() as owner:
        modes = (await owner.post("/api/v1/pause", json={"paused": False})).json()["workspaces"]
        assert not any(m["paused"] for m in modes)
    for token in (personal, work):
        async with server.client(token) as c:
            assert (await c.get("/api/v1/threads")).status_code == 200


async def test_paused_agent_cant_be_handed_work(server: Server) -> None:
    a = await server.add_agent("alpha")
    await server.add_agent("beta")
    async with server.client() as owner:
        await owner.patch("/api/v1/agents/beta", json={"is_active": False})
    async with server.client(a) as c:
        r = await c.post("/api/v1/tasks", json={"title": "Do it", "owner": "beta"})
        assert r.status_code == 422 and "paused" in r.json()["detail"]
