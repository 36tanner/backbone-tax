"""Playbooks: a run starts the steps that wait on nothing, and each later step once its inputs are done."""

from __future__ import annotations

from typing import Any

from tests.conftest import Server


async def run_of(server: Server, run_id: int) -> dict[str, Any]:
    async with server.client() as c:
        runs = (await c.get("/api/v1/playbook-runs")).json()["runs"]
    return next(r for r in runs if r["id"] == run_id)


def steps(run: dict[str, Any]) -> dict[str, tuple[str, str, int | None]]:
    return {s["key"]: (s["agent"], s["status"], s["task_id"]) for s in run["steps"]}


async def finish(server: Server, token: str | None, task_id: int, output: str = "Done.") -> None:
    async with server.client(token) if token else server.client() as c:
        r = await c.patch(f"/api/v1/tasks/{task_id}", json={"status": "done", "output": output})
        assert r.status_code == 200, r.text


async def test_ship_a_feature_runs_step_by_step_and_carries_outputs(server: Server) -> None:
    claude = await server.add_agent("claude")
    grok = await server.add_agent("grok")
    async with server.client() as c:
        books = {p["id"]: p for p in (await c.get("/api/v1/playbooks")).json()["playbooks"]}
        assert {"ship-feature", "fix-bug", "research-brief"} <= set(books)
        assert books["ship-feature"]["builtin"] and books["ship-feature"]["roles"] == ["builder", "reviewer"]

        r = await c.post(
            "/api/v1/playbooks/ship-feature/run", json={"goal": "Dark mode", "roles": {"builder": "claude"}}
        )
        assert r.status_code == 422 and "reviewer" in r.text
        r = await c.post(
            "/api/v1/playbooks/ship-feature/run",
            json={
                "goal": "Dark mode",
                "roles": {"builder": "claude", "reviewer": "grok"},
                "notes": "Match the brand blue.",
            },
        )
        assert r.status_code == 201, r.text
        run = r.json()
        assert run["status"] == "running" and run["name"] == "Ship a feature"
        s = steps(run)
        assert s["spec"][:2] == ("claude", "todo") and s["build"] == ("claude", "waiting", None)
        assert s["review"] == ("grok", "waiting", None) and s["signoff"] == ("owner", "waiting", None)

        thread = (await c.get(f"/api/v1/threads/{run['thread_id']}")).json()
        assert thread["thread"]["title"] == "Ship a feature: Dark mode"
        intro = thread["messages"][0]
        assert intro["kind"] == "system" and intro["mentions"] == []
        assert "1. Spec: **claude**" in intro["body"] and "4. Sign off: you, after Review" in intro["body"]
        spec = (await c.get(f"/api/v1/tasks/{s['spec'][2]}")).json()
        assert (
            spec["title"] == "Spec: Dark mode" and spec["owner"] == "claude" and spec["thread_id"] == run["thread_id"]
        )
        assert "Match the brand blue." in spec["description"] and "Step 1 of 4" in spec["description"]

    # The reviewer hasn't been pulled in yet.
    async with server.client(grok) as gc:
        assert (await gc.get("/api/v1/inbox", params={"mark_read": False})).json()["mentions_you"] == []

    await finish(server, claude, s["spec"][2], "Spec saved as spec/dark-mode. Thanks @grok for the palette.")
    s = steps(await run_of(server, run["id"]))
    assert s["spec"][1] == "done" and s["build"][1] == "todo" and s["review"][1] == "waiting"
    async with server.client() as c:
        build = (await c.get(f"/api/v1/tasks/{s['build'][2]}")).json()
    assert "Spec saved as spec/dark-mode" in build["description"]
    assert "@grok" not in build["description"]  # carried-over @handles don't page anyone

    await finish(server, claude, s["build"][2], "PR #12, tests green.")
    s = steps(await run_of(server, run["id"]))
    assert s["review"][1] == "todo"
    async with server.client(grok) as gc:
        assert (await gc.get("/api/v1/inbox", params={"mark_read": False})).json()["mentions_you"]

    await finish(server, grok, s["review"][2], "Approved.")
    s = steps(await run_of(server, run["id"]))
    assert s["signoff"][:2] == ("owner", "todo")
    async with server.client() as c:
        mine = (await c.get("/api/v1/tasks", params={"owner": "owner", "status": "open"})).json()["tasks"]
        assert [t["title"] for t in mine] == ["Sign off: Dark mode"]

    await finish(server, None, s["signoff"][2], "Shipped.")
    done = await run_of(server, run["id"])
    assert done["status"] == "done" and done["finished_at"]


async def test_custom_playbooks_wait_for_every_input_and_can_be_cancelled(server: Server) -> None:
    a = await server.add_agent("alpha")
    await server.add_agent("beta")
    async with server.client() as c:
        bad = {
            "name": "Broken",
            "steps": [{"title": "Two", "role": "x", "after": ["one"]}, {"title": "One", "role": "x"}],
        }
        r = await c.post("/api/v1/playbooks", json=bad)
        assert r.status_code == 422 and "isn't a step listed before it" in r.text
        assert (await c.put("/api/v1/playbooks/ship-feature", json=bad)).status_code == 422

        body = {
            "name": "Launch post",
            "steps": [
                {"title": "Draft: {goal}", "role": "Writer", "required_output": "The draft"},
                {"title": "Images: {goal}", "role": "designer"},
                {"key": "edit", "title": "Edit: {goal}", "role": "writer", "after": ["draft-goal", "images-goal"]},
            ],
        }
        r = await c.post("/api/v1/playbooks", json=body)
        assert r.status_code == 201, r.text
        pb = r.json()
        assert pb["id"] == "launch-post" and pb["roles"] == ["writer", "designer"] and not pb["builtin"]
        assert [st["key"] for st in pb["steps"]] == ["draft-goal", "images-goal", "edit"]
        assert (await c.post("/api/v1/playbooks", json=body)).json()["id"] == "launch-post-2"

        r = await c.post(
            "/api/v1/playbooks/launch-post/run", json={"goal": "v1.0", "roles": {"writer": "alpha", "designer": "beta"}}
        )
        assert r.status_code == 201, r.text
        run = r.json()
        s = steps(run)
        assert s["draft-goal"][1] == "todo" and s["images-goal"][1] == "todo" and s["edit"][1] == "waiting"

    await finish(server, a, s["draft-goal"][2], "Draft in docs/launch.md")
    assert steps(await run_of(server, run["id"]))["edit"][1] == "waiting"  # still waiting on images

    async with server.client() as c:
        r = await c.post(f"/api/v1/playbook-runs/{run['id']}/cancel")
        assert r.status_code == 200 and r.json()["status"] == "cancelled"
        assert steps(r.json())["images-goal"][1] == "cancelled" and steps(r.json())["edit"][1] == "waiting"
        assert (await c.post(f"/api/v1/playbook-runs/{run['id']}/cancel")).status_code == 409

        # Editing a playbook doesn't touch runs; deleting removes it from the list.
        r = await c.put("/api/v1/playbooks/launch-post", json={**body, "name": "Launch post v2"})
        assert r.status_code == 200 and r.json()["name"] == "Launch post v2"
        assert (await c.delete("/api/v1/playbooks/launch-post")).status_code == 204
        ids = [p["id"] for p in (await c.get("/api/v1/playbooks")).json()["playbooks"]]
        assert "launch-post" not in ids and "launch-post-2" in ids
        assert (await run_of(server, run["id"]))["name"] == "Launch post"

        # Agents can read playbooks but not run or change them.
        async with server.client(a) as ac:
            assert (await ac.get("/api/v1/playbooks")).status_code == 200
            assert (await ac.post("/api/v1/playbooks/fix-bug/run", json={"goal": "x"})).status_code == 403
