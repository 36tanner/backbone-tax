"""Integrations: signed webhooks that turn GitHub, Azure DevOps, Databricks and any JSON into threads."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from typing import Any

import httpx2

from .conftest import Server


async def _integration(server: Server, kind: str, **body: Any) -> dict[str, Any]:
    async with server.client() as owner:
        r = await owner.post("/api/v1/integrations", json={"kind": kind, **body})
        assert r.status_code == 201, r.text
        return r.json()


async def _github(
    hook: dict[str, Any], event: str, payload: dict[str, Any], delivery: str | None = None, secret: str | None = None
) -> httpx2.Response:
    raw = json.dumps(payload).encode()
    sig = hmac.new((secret or hook["secret"]).encode(), raw, hashlib.sha256).hexdigest()
    headers = {"X-GitHub-Event": event, "X-Hub-Signature-256": f"sha256={sig}", "Content-Type": "application/json"}
    if delivery:
        headers["X-GitHub-Delivery"] = delivery
    async with httpx2.AsyncClient() as c:
        return await c.post(hook["url"], content=raw, headers=headers)


def _basic(secret: str) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"backbone:{secret}".encode()).decode()}


async def _thread(server: Server, title: str) -> dict[str, Any]:
    async with server.client() as owner:
        threads = (await owner.get("/api/v1/threads")).json()["threads"]
        match = [t for t in threads if t["title"] == title]
        assert match, [t["title"] for t in threads]
        return (await owner.get(f"/api/v1/threads/{match[0]['id']}")).json()


REPO = {"full_name": "acme/app"}
PR = {
    "number": 12,
    "title": "Add login",
    "html_url": "https://github.com/acme/app/pull/12",
    "body": "Closes #3. cc @claude-code",
    "head": {"ref": "login"},
    "base": {"ref": "main"},
}


async def test_github_events_stack_in_one_thread_per_pull_request(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    hook = await _integration(server, "github", notify=["claude-code"])
    assert hook["url"].endswith(f"/hooks/{hook['id']}") and hook["secret"].startswith("bbh_")
    assert hook["agent"] == "github"

    r = await _github(hook, "ping", {"zen": "Keep it logically awesome."})
    assert r.status_code == 202 and r.json()["posted"] is False
    assert (await _github(hook, "ping", {}, secret="bbh_wrong")).status_code == 401
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook["url"].replace(hook["id"], "nope"), json={})).status_code == 401

    sender = {"login": "octocat"}
    r = await _github(
        hook, "pull_request", {"action": "opened", "pull_request": PR, "repository": REPO, "sender": sender}, "d1"
    )
    assert r.status_code == 200 and r.json()["posted"] is True, r.text
    review = {"state": "changes_requested", "body": "Needs tests.", "html_url": "https://github.com/x"}
    await _github(
        hook,
        "pull_request_review",
        {"action": "submitted", "review": review, "pull_request": PR, "repository": REPO, "sender": sender},
        "d2",
    )
    run = {
        "name": "CI",
        "conclusion": "failure",
        "head_branch": "login",
        "html_url": "https://github.com/r",
        "pull_requests": [{"number": 12}],
    }
    await _github(hook, "workflow_run", {"action": "completed", "workflow_run": run, "repository": REPO}, "d3")
    # A retried delivery is dropped; an event we don't handle is acknowledged and skipped.
    await _github(
        hook, "pull_request", {"action": "opened", "pull_request": PR, "repository": REPO, "sender": sender}, "d1"
    )
    r = await _github(hook, "pull_request", {"action": "labeled", "pull_request": PR, "repository": REPO}, "d4")
    assert r.status_code == 202 and r.json()["posted"] is False

    view = await _thread(server, "PR acme/app#12: Add login")
    bodies = [m["body"] for m in view["messages"]]
    assert len(bodies) == 3, bodies
    assert "opened pull request [#12](https://github.com/acme/app/pull/12)" in bodies[0]
    assert "@​claude-code" in bodies[0]  # someone else's @handle never pages your agent
    assert "requested changes" in bodies[1] and "Workflow **CI** failed" in bodies[2]
    assert [m["author"] for m in view["messages"]] == ["github"] * 3
    # Notified when the thread starts and when something needs attention, not for every event.
    assert [m["mentions"] for m in view["messages"]] == [["claude-code"], ["claude-code"], ["claude-code"]]

    async with server.client(claude) as c:
        assert (await c.get("/api/v1/inbox")).json()["unread_count"] == 3
    async with server.client() as owner:
        listed = (await owner.get("/api/v1/integrations")).json()["integrations"]
        assert (listed[0]["event_count"], listed[0]["last_event"]) == (3, "skipped pull_request labeled")


async def test_azure_devops_databricks_and_generic(server: Server) -> None:
    await server.add_agent("grok")
    ado = await _integration(server, "azure_devops", name="Contoso DevOps")
    payload = {
        "id": "evt-1",
        "eventType": "git.pullrequest.created",
        "message": {"markdown": "Jamal created pull request 5 (Fix build) in Web"},
        "resource": {"pullRequestId": 5, "title": "Fix build", "repository": {"name": "Web"}},
    }
    async with httpx2.AsyncClient() as c:
        assert (await c.post(ado["url"], json=payload)).status_code == 401  # unsigned
        r = await c.post(ado["url"], json=payload, headers=_basic(ado["secret"]))
        assert r.status_code == 200, r.text
    view = await _thread(server, "PR Web!5: Fix build")
    assert view["messages"][0]["body"] == "Jamal created pull request 5 (Fix build) in Web"
    assert view["messages"][0]["author"] == "azure-devops"

    dbx = await _integration(server, "databricks", notify=["owner"])
    failure = {
        "event_type": "jobs.on_failure",
        "workspace_id": 1,
        "run": {"run_id": 99},
        "job": {"job_id": 7, "name": "nightly-etl"},
    }
    async with httpx2.AsyncClient() as c:
        r = await c.post(dbx["url"], json=failure, headers=_basic(dbx["secret"]))
        assert r.status_code == 200, r.text
    view = await _thread(server, "Databricks job: nightly-etl")
    assert view["messages"][0]["body"] == "Job **nightly-etl** failed (run 99)"
    assert view["messages"][0]["mentions"] == ["owner"]  # lands in Needs you

    hook = await _integration(server, "generic", name="Snowflake alerts")
    async with httpx2.AsyncClient() as c:
        r = await c.post(
            hook["url"],
            json={"subject": "row counts", "text": "orders dropped 40% @grok"},
            headers={"Authorization": f"Bearer {hook['secret']}"},
        )
        assert r.status_code == 200, r.text
        r = await c.post(hook["url"], content=b"plain text works too", headers={"X-Backbone-Secret": hook["secret"]})
        assert r.status_code == 200, r.text
    view = await _thread(server, "Webhook: row counts")
    assert view["messages"][0]["mentions"] == [] and "@​grok" in view["messages"][0]["body"]
    await _thread(server, "Webhook: messages")


async def test_pausing_rotating_and_limits(server: Server) -> None:
    agent = await server.add_agent("claude")
    hook = await _integration(server, "generic", name="Alerts")
    auth = {"Authorization": f"Bearer {hook['secret']}"}
    async with server.client() as owner:
        r = await owner.patch(f"/api/v1/integrations/{hook['id']}", json={"paused": True})
        assert r.json()["paused"] is True
    async with httpx2.AsyncClient() as c:
        r = await c.post(hook["url"], json={"text": "hi"}, headers=auth)
        assert r.status_code == 202 and r.json()["why"] == "paused by the owner"
    async with server.client() as owner:
        await owner.patch(f"/api/v1/integrations/{hook['id']}", json={"paused": False})
        await owner.patch("/api/v1/workspaces/default", json={"paused": True})
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook["url"], json={"text": "hi"}, headers=auth)).status_code == 202  # the mode is paused
    async with server.client() as owner:
        await owner.patch("/api/v1/workspaces/default", json={"paused": False})
        rotated = (await owner.patch(f"/api/v1/integrations/{hook['id']}", json={"new_secret": True})).json()
    assert rotated["secret"] != hook["secret"] and rotated["url"] == hook["url"]
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook["url"], json={"text": "hi"}, headers=auth)).status_code == 401
        r = await c.post(hook["url"], json={"text": "hi"}, headers={"Authorization": f"Bearer {rotated['secret']}"})
        assert r.status_code == 200
        assert (await c.post(hook["url"], content=b"x" * 1_100_000, headers=auth)).status_code == 413

    async with server.client(agent) as c:
        # Integrations post; they don't take tasks or get paged, and agents can't manage them.
        r = await c.post("/api/v1/tasks", json={"title": "Fix it", "owner": "webhook"})
        assert r.status_code == 422 and "integration" in r.json()["detail"]
        r = await c.post("/api/v1/threads", json={"title": "x", "body": "hi", "mentions": ["webhook"]})
        assert r.status_code == 422
        assert (await c.get("/api/v1/integrations")).status_code == 403
    async with server.client() as owner:
        assert (await owner.post("/api/v1/integrations", json={"kind": "jira"})).status_code == 422
        assert (
            await owner.post("/api/v1/integrations", json={"kind": "github", "notify": ["nobody"]})
        ).status_code == 422
        assert (await owner.delete(f"/api/v1/integrations/{hook['id']}")).status_code == 204
        assert (await owner.get("/api/v1/integrations")).json()["integrations"] == []
    async with httpx2.AsyncClient() as c:
        assert (await c.post(hook["url"], json={"text": "hi"}, headers=auth)).status_code == 401


async def test_integrations_stay_in_their_mode(server: Server) -> None:
    async with server.client() as owner:
        await owner.post("/api/v1/workspaces", json={"name": "Work", "kind": "work"})
        r = await owner.post("/api/v1/integrations", json={"kind": "github"}, headers={"X-Backbone-Workspace": "work"})
        hook = r.json()
        assert (await owner.get("/api/v1/integrations")).json()["integrations"] == []
    r = await _github(
        hook,
        "issues",
        {
            "action": "opened",
            "issue": {"number": 1, "title": "Bug", "body": "It broke"},
            "repository": REPO,
            "sender": {"login": "a"},
        },
    )
    assert r.status_code == 200
    async with server.client() as owner:
        assert (await owner.get("/api/v1/threads")).json()["threads"] == []
        work = (await owner.get("/api/v1/threads", headers={"X-Backbone-Workspace": "work"})).json()["threads"]
        assert [t["title"] for t in work] == ["Issue acme/app#1: Bug"]
