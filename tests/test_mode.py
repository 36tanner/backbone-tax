"""Who a mode is for, the autonomy dial, light predictions, Needs you in one request, and taking your
knowledge with you (including ChatGPT and Claude exports)."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from datetime import timedelta
from typing import Any

from sqlalchemy import update

from backbone.db.models import Task, UsageRecord, utcnow

from .conftest import Server


def on_server(server: Server, coro: Any) -> Any:
    """Run a coroutine on the server's own event loop (its database pool belongs to that loop)."""
    loop = next(iter(server.app.state.hub.relay._tasks)).get_loop()
    return asyncio.run_coroutine_threadsafe(coro, loop).result(15)


async def finish(server: Server, token: str, title: str, n: int = 1, description: str = "") -> list[int]:
    ids = []
    async with server.client() as owner, server.client(token) as agent:
        me = (await agent.get("/api/v1/me")).json()["id"]
        for i in range(n):
            t = (
                await owner.post(
                    "/api/v1/tasks", json={"title": f"{title} {i}", "owner": me, "description": description}
                )
            ).json()
            await agent.patch(f"/api/v1/tasks/{t['id']}", json={"status": "in_progress"})
            r = await agent.patch(f"/api/v1/tasks/{t['id']}", json={"status": "done", "output": f"Did {title} {i}"})
            assert r.status_code == 200, r.text
            ids.append(t["id"])
    return ids


async def test_needs_in_one_request(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    async with server.client() as owner, server.client(claude) as c:
        t = (await c.post("/api/v1/tasks", json={"title": "Check the draft", "owner": "owner"})).json()
        await c.patch(f"/api/v1/tasks/{t['id']}", json={"status": "review", "output": "draft.md"})
        await c.post("/api/v1/threads", json={"title": "Budget", "body": "@owner which card?"})
        b = (await owner.post("/api/v1/tasks", json={"title": "Deploy", "owner": "claude-code"})).json()
        await c.patch(f"/api/v1/tasks/{b['id']}", json={"status": "blocked", "note": "No SSH key"})

        # Claude finishing a task you gave it is news, not something to answer.
        d = (await owner.post("/api/v1/tasks", json={"title": "Tidy imports", "owner": "claude-code"})).json()
        await c.patch(f"/api/v1/tasks/{d['id']}", json={"status": "done", "output": "done"})

        needs = (await owner.get("/api/v1/needs")).json()
        assert needs["count"] == 3, needs["items"]
        assert sum(t["n"] for t in needs["other_unread"]) >= 1
        assert [i["what"] for i in needs["items"]] == ["review", "question", "blocked"]
        assert needs["mentions"][0]["title"] == "Budget"
        assert needs["stuck"][0]["title"] == "Deploy" and needs["stuck"][0]["reason"] is None
        counts = (await owner.get("/api/v1/needs/counts")).json()["counts"]
        assert counts == {"default": 3} or 3 in counts.values()
        assert (await c.get("/api/v1/needs")).status_code == 403


async def test_profiles_and_autonomy(server: Server) -> None:
    async with server.client() as owner:
        s = (await owner.get("/api/v1/mode/settings")).json()
        assert s["profile"] is None and s["autonomy"] == "routine"
        assert {p["id"] for p in s["profile_options"]} >= {"student", "trades", "quant"}
        assert (await owner.put("/api/v1/mode/profile", json={"profile": "astronaut"})).status_code == 422

        r = (await owner.put("/api/v1/mode/profile", json={"profile": "quant"})).json()
        assert r["profile"] == "quant" and r["autonomy"] == "ask"  # a quant starts at Ask me first
        assert "No live trades" in r["added"] and "Research to backtest" in r["added"]
        assert (await owner.get("/api/v1/answers/settings")).json()["enabled"] is False
        again = (await owner.put("/api/v1/mode/profile", json={"profile": "quant"})).json()
        assert again["added"] == []  # nothing twice
        orders = (await owner.get("/api/v1/context", params={"tag": "decision"})).json()["entries"]
        assert any(o["title"] == "No live trades" for o in orders)
        books = (await owner.get("/api/v1/playbooks")).json()["playbooks"]
        assert any(b["name"] == "Research to backtest" for b in books)

        # Switching profile adds, never removes, and doesn't move the dial you already set.
        r = (await owner.put("/api/v1/mode/profile", json={"profile": "student"})).json()
        assert r["autonomy"] == "ask" and "Cite sources" in r["added"]
        assert r["connections_first"][0] == "capture"

        r = (await owner.put("/api/v1/mode/autonomy", json={"autonomy": "more"})).json()
        assert r["autonomy"] == "more"
        assert (await owner.get("/api/v1/answers/settings")).json()["enabled"] is True
        assert (await owner.put("/api/v1/mode/autonomy", json={"autonomy": "yolo"})).status_code == 422


async def test_predictions_and_nudges(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    await finish(server, claude, "Backtest the momentum strategy", 5, "backtest returns sharpe drawdown")
    await finish(server, grok, "Send the invoice to the client", 5, "invoice billing payment")

    async with server.client() as owner:
        s = (
            await owner.get("/api/v1/insights/suggest-owner", params={"text": "backtest a mean reversion idea"})
        ).json()
        assert s["suggestions"][0]["agent"] == "claude-code" and s["based_on"] == 10
        s = (await owner.get("/api/v1/insights/suggest-owner", params={"text": "chase the unpaid invoice"})).json()
        assert s["suggestions"][0]["agent"] == "grok"
        pace = (await owner.get("/api/v1/insights/pace")).json()["agents"]
        assert {p["agent"] for p in pace} == {"claude-code", "grok"} and all(p["enough"] for p in pace)

        t = (await owner.post("/api/v1/tasks", json={"title": "Backtest pairs trading", "owner": "claude-code"})).json()
    async with server.client(claude) as c:
        await c.patch(f"/api/v1/tasks/{t['id']}", json={"status": "in_progress"})
    async with server.client() as owner:
        eta = (await owner.get(f"/api/v1/tasks/{t['id']}/eta")).json()["eta"]
        assert eta["late"] is False and "5 tasks" in eta["why"]
        assert not (await owner.get("/api/v1/needs")).json()["stuck"]

    # Quiet for 5 hours, when claude-code usually takes minutes: stalled, with the reason.
    async with server.db_session() as s:
        await s.execute(update(Task).where(Task.id == t["id"]).values(updated_at=utcnow() - timedelta(hours=5)))
    async with server.client() as owner:
        stuck = (await owner.get("/api/v1/needs")).json()["stuck"]
        assert stuck[0]["id"] == t["id"] and "usually finishes in" in stuck[0]["reason"]

        # Ask me first: never nudges.
        await owner.put("/api/v1/mode/autonomy", json={"autonomy": "ask"})
    autopilot = server.app.state.hub.autopilot
    assert on_server(server, autopilot.check()) == 0
    async with server.client() as owner:
        await owner.put("/api/v1/mode/autonomy", json={"autonomy": "routine"})
    assert on_server(server, autopilot.check()) == 1
    assert on_server(server, autopilot.check()) == 0  # routine nudges once
    async with server.client(claude) as c:
        inbox = (await c.get("/api/v1/inbox")).json()
        nudge = [m for th in inbox["threads"] for m in th["messages"] if m["kind"] == "system"]
        assert nudge and "quick check-in" in nudge[0]["body"] and "claude-code" in nudge[0]["mentions"]
    async with server.client() as owner:
        history = (await owner.get(f"/api/v1/tasks/{t['id']}")).json()["history"]
        assert any(e["type"] == "nudge" for e in history)

    # Spend: an EWMA of past days, projected to the end of the month.
    async with server.client(claude) as c:
        for _ in range(4):
            assert (await c.post("/api/v1/usage", json={"model": "x", "cost_usd": 2.0})).status_code == 201
    async with server.db_session() as s:
        ids = [r.id for r in (await s.execute(UsageRecord.__table__.select())).all()]
        for n, rid in enumerate(ids):
            await s.execute(
                update(UsageRecord).where(UsageRecord.id == rid).values(created_at=utcnow() - timedelta(days=n + 1))
            )
    async with server.client() as owner:
        f = (await owner.get("/api/v1/insights/spend")).json()
        assert f["active_days"] == 4 and f["enough"] and f["pace_per_day"] > 0
        assert len(f["daily"]) == 28 and f["month_projected"] >= f["month_to_date"]


def chatgpt_zip() -> bytes:
    conv = {
        "title": "Pricing ideas",
        "create_time": 1765400000,
        "conversation_id": "c-1",
        "current_node": "n3",
        "mapping": {
            "n1": {"id": "n1", "message": None, "parent": None, "children": ["n2"]},
            "n2": {"id": "n2", "parent": "n1", "message": {"author": {"role": "user"}, "content": {"content_type": "text", "parts": ["Annual plan at $90?"]}}},
            "n3": {"id": "n3", "parent": "n2", "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["Yes, two months free reads well."]}}},
            "n4": {"id": "n4", "parent": "n2", "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["(an abandoned branch)"]}}},
        },
    }  # fmt: skip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("conversations.json", json.dumps([conv]))
        z.writestr("chat.html", "<html></html>")
    return buf.getvalue()


CLAUDE = [
    {
        "uuid": "u-1",
        "name": "Thesis outline",
        "created_at": "2026-11-02T10:00:00Z",
        "chat_messages": [
            {"sender": "human", "text": "Outline chapter 2 on coral bleaching."},
            {"sender": "assistant", "text": "", "content": [{"type": "text", "text": "1. Causes 2. Data 3. Gaps"}]},
        ],
    }
]


async def test_take_your_knowledge_with_you(server: Server) -> None:
    claude = await server.add_agent("claude-code")
    await finish(server, claude, "Write the onboarding guide")
    async with server.client() as owner:
        await owner.put("/api/v1/mode/profile", json={"profile": "trades"})
        await owner.put(
            "/api/v1/context", json={"title": "Truck", "content": "2019 F-150, plate on file.", "key": "truck"}
        )

        r = await owner.get("/api/v1/export")
        assert r.headers["content-disposition"].startswith("attachment")
        pack = r.json()
        assert pack["format"] == "backbone-knowledge" and len(pack["modes"]) == 1
        text = r.text
        assert "bba_" not in text and "token" not in json.dumps(pack["modes"][0]["crew"])
        brief = (await owner.get("/api/v1/export/brief")).text
        assert "Keep it short" in brief and "Truck" in brief and "Write the onboarding guide" in brief

        # A fresh mode (or a new account) gets it all back.
        new = (await owner.post("/api/v1/workspaces", json={"name": "Fresh start"})).json()["id"]
        h = {"X-Backbone-Workspace": new}
        r = await owner.post("/api/v1/import", content=json.dumps(pack).encode(), headers=h)
        assert r.status_code == 200, r.text
        res = r.json()
        assert res["source"] == "backbone" and res["notes_added"] >= 4 and res["playbooks_added"] == 1
        assert res["crew_to_add"] == [{"id": "claude-code", "name": "claude-code"}]
        again = (await owner.post("/api/v1/import", content=json.dumps(pack).encode(), headers=h)).json()
        assert again["notes_added"] == 0
        found = (await owner.get("/api/v1/context", params={"q": "F-150"}, headers=h)).json()["entries"]
        assert found and found[0]["title"] == "Truck"
        done = (await owner.get("/api/v1/context", params={"q": "onboarding guide"}, headers=h)).json()["entries"]
        assert done[0]["title"].startswith("Done: Write the onboarding guide")
        assert (await owner.get("/api/v1/mode/settings", headers=h)).json()["profile"] == "trades"

        # ChatGPT and Claude exports become searchable notes, following the branch you ended on.
        r = (await owner.post("/api/v1/import", content=chatgpt_zip(), headers=h)).json()
        assert r["source"] == "chatgpt" and r["notes_added"] == 1
        note = (await owner.get("/api/v1/context", params={"q": "annual plan"}, headers=h)).json()["entries"][0]
        assert note["title"] == "ChatGPT: Pricing ideas" and "chatgpt" in note["tags"]
        full = (await owner.get("/api/v1/context", params={"id": note["id"]}, headers=h)).json()["entries"][0]
        assert "two months free" in full["content"] and "abandoned" not in full["content"]
        r = (await owner.post("/api/v1/import", content=json.dumps(CLAUDE).encode(), headers=h)).json()
        assert r["source"] == "claude" and r["notes_added"] == 1
        assert (await owner.get("/api/v1/context", params={"q": "coral"}, headers=h)).json()["entries"]

        bad = await owner.post("/api/v1/import", content=b'{"hello": 1}', headers=h)
        assert bad.status_code == 422 and "ChatGPT" in bad.json()["detail"]
        assert (await owner.post("/api/v1/import", content=b"", headers=h)).status_code == 400
