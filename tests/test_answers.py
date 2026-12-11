"""Auto-answers: questions for the owner that a standing order settles get answered, with an undo."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from backbone.answerer import Verdict, decide
from tests.conftest import Server
from tests.test_dispatch import Fake


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[Fake]:
    f = Fake()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f.url)
    yield f
    f.httpd.shutdown()


def verdict(covered: str, stakes: str, orders: list[str], reply: str = "", reason: str = "") -> dict[str, Any]:
    body = {"covered": covered, "stakes": stakes, "orders": orders, "reply": reply, "reason": reason}
    return {
        "id": "msg_v",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-5",
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1200,
            "output_tokens": 80,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": 0,
        },
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig"},
            {"type": "text", "text": json.dumps(body)},
        ],
    }


async def answers(server: Server, until: Callable[[list[dict]], bool]) -> list[dict]:
    async with server.client() as c:
        for _ in range(200):
            out = (await c.get("/api/v1/answers")).json()["answers"]
            if until(out):
                return out
            await asyncio.sleep(0.05)
    raise AssertionError(f"answers never matched: {out}")


async def ask(server: Server, token: str, body: str, thread_id: int | None = None) -> tuple[int, int]:
    async with server.client(token) as c:
        if thread_id is None:
            r = await c.post("/api/v1/threads", json={"title": "Release", "body": body})
        else:
            r = await c.post(f"/api/v1/threads/{thread_id}/messages", json={"body": body})
        assert r.status_code == 201, r.text
        return r.json()["thread_id"], r.json()["message"]["id"]


async def standing_order(server: Server, key: str, content: str) -> None:
    async with server.client() as c:
        r = await c.put("/api/v1/context", json={"key": key, "title": key, "content": content, "tags": ["decision"]})
        assert r.status_code in (200, 201), r.text


def test_our_rules_hold_even_when_the_model_says_yes() -> None:
    known = {"decision/deploys"}
    ok = Verdict(covered="fully", stakes="low", orders=["decision/deploys"], reply="Go ahead.", reason="Covered.")
    assert decide(ok, known) == (True, "Covered.")
    assert decide(ok.model_copy(update={"covered": "partly"}), known)[0] is False
    assert "stake" in decide(ok.model_copy(update={"stakes": "high"}), known)[1].lower()
    assert decide(ok.model_copy(update={"orders": ["decision/made-up"]}), known)[0] is False
    assert decide(ok.model_copy(update={"reply": "  "}), known)[0] is False


async def test_a_settled_question_is_answered_and_the_owner_can_keep_it(server: Server, fake: Fake) -> None:
    server.settings.anthropic_api_key = "sk-test"
    token = await server.add_agent("grok")
    async with server.client() as c:
        s = (await c.get("/api/v1/answers/settings")).json()
        assert s == {
            "enabled": False,
            "available": True,
            "model": "claude-opus-5-5",
            "orders": 0,
            "answered_7d": 0,
            "escalated_7d": 0,
        }

    # Off by default: nothing is checked.
    await ask(server, token, "@owner can I deploy on Friday?")
    async with server.client() as c:
        assert (await c.put("/api/v1/answers/settings", json={"enabled": True})).json()["enabled"] is True
    # On, but with no standing orders there's nothing to answer from: still no call.
    await ask(server, token, "@owner can I deploy on Friday?")
    await asyncio.sleep(0.3)
    assert fake.requests == []

    await standing_order(server, "decision/deploys", "Deploy any weekday before 3pm. Never on weekends.")
    fake.replies = [
        verdict(
            "fully",
            "low",
            ["decision/deploys"],
            "Yes: Friday is a weekday, so deploy before 3pm.",
            "Covered by decision/deploys.",
        )
    ]
    thread_id, question_id = await ask(server, token, "@owner ok to deploy the pricing fix Friday morning?")
    rows = await answers(server, lambda a: any(x["status"] == "answered" for x in a))
    row = rows[0]
    assert row["asker"] == "grok" and row["question_id"] == question_id and row["thread_id"] == thread_id
    assert row["orders"][0]["key"] == "decision/deploys" and row["orders"][0]["id"]
    assert row["reason"] == "Covered by decision/deploys."

    req = fake.requests[0]
    assert req["path"].startswith("/v1/messages")
    assert req["headers"]["authorization"] == "Bearer sk-test"
    assert "server-side-fallback-2026-07-01" in req["headers"]["anthropic-beta"]
    body = req["json"]
    assert body["model"] == "claude-opus-5-5" and body["fallbacks"] == "default"
    assert body["cache_control"] == {"type": "ephemeral"} and "thinking" not in body
    assert body["output_config"]["effort"] == "low" and body["output_config"]["format"]["type"] == "json_schema"
    system = body["system"][0]["text"]
    assert "<standing_orders>" in system and "Never on weekends." in system
    prompt = body["messages"][0]["content"]
    assert '<message from="@grok">' in prompt and "pricing fix Friday morning" in prompt

    async with server.client() as c:
        thread = (await c.get(f"/api/v1/threads/{thread_id}")).json()
        reply = thread["messages"][-1]
        assert reply["author"] == "owner" and reply["mentions"] == ["grok"] and reply["reply_to"] == question_id
        assert reply["body"].startswith("@grok Yes: Friday is a weekday") and "`decision/deploys`" in reply["body"]

        # The check is billed to the owner in the ledger.
        usage = (await c.get("/api/v1/usage", params={"days": 1})).json()
        assert {a["key"]: a["input_tokens"] for a in usage["by_agent"]}["owner"] == 1200

        r = await c.post(f"/api/v1/answers/{row['id']}/keep")
        assert r.status_code == 200 and r.json()["status"] == "kept"
        s = (await c.get("/api/v1/answers/settings")).json()
        assert s["orders"] == 1 and s["answered_7d"] == 1

        # Agents can't read or change auto-answers.
        async with server.client(token) as ac:
            assert (await ac.get("/api/v1/answers")).status_code == 403


async def test_anything_unsettled_waits_for_the_owner_and_undo_takes_an_answer_back(server: Server, fake: Fake) -> None:
    server.settings.anthropic_api_key = "sk-test"
    token = await server.add_agent("grok")
    async with server.client() as c:
        await c.put("/api/v1/answers/settings", json={"enabled": True})
    await standing_order(server, "decision/deploys", "Deploy any weekday before 3pm.")

    fake.replies = [verdict("partly", "low", ["decision/deploys"], "", "No order covers database migrations.")]
    thread_id, _ = await ask(server, token, "@owner can I run the migration during the deploy?")
    rows = await answers(server, lambda a: a and a[0]["status"] == "escalated")
    assert rows[0]["reason"] == "No order covers database migrations."

    fake.replies = [verdict("fully", "high", ["decision/deploys"], "Yes.", "Covered.")]
    await ask(server, token, "@owner can I delete the old customer table during the deploy?", thread_id)
    rows = await answers(server, lambda a: len(a) == 2 and a[0]["status"] == "escalated")
    assert "stake" in rows[0]["reason"].lower()

    fake.replies = [verdict("fully", "low", ["decision/deploys"], "Yes, before 3pm.", "Covered.")]
    _, q3 = await ask(server, token, "@owner deploy at 1pm today?", thread_id)
    rows = await answers(server, lambda a: len(a) == 3 and a[0]["status"] == "answered")
    async with server.client() as c:
        r = await c.post(f"/api/v1/answers/{rows[0]['id']}/undo")
        assert r.status_code == 200 and r.json()["status"] == "undone"
        last = (await c.get(f"/api/v1/threads/{thread_id}")).json()["messages"][-1]
        assert last["author"] == "owner" and last["mentions"] == ["grok"] and "Scratch that" in last["body"]
        assert (await c.post(f"/api/v1/answers/{rows[0]['id']}/undo")).status_code == 422

    # A failed call leaves the question with the owner too.
    fake.status = 500
    fake.replies = lambda req: {"type": "error", "error": {"type": "api_error", "message": "boom"}}
    await ask(server, token, "@owner deploy at 2pm too?", thread_id)
    rows = await answers(server, lambda a: len(a) == 4 and a[0]["status"] == "failed")
    assert "500" in rows[0]["reason"]
    assert q3 == rows[1]["question_id"]


async def test_repeat_askers_and_task_announcements_go_to_the_owner(server: Server, fake: Fake) -> None:
    server.settings.anthropic_api_key = "sk-test"
    token = await server.add_agent("grok")
    async with server.client() as c:
        await c.put("/api/v1/answers/settings", json={"enabled": True})
    await standing_order(server, "decision/deploys", "Deploy any weekday before 3pm.")
    fake.replies = lambda req: verdict("fully", "low", ["decision/deploys"], "Yes.", "Covered.")

    thread_id, _ = await ask(server, token, "@owner deploy now?")
    await answers(server, lambda a: len(a) == 1 and a[0]["status"] == "answered")
    await ask(server, token, "@owner and now?", thread_id)
    await answers(server, lambda a: len(a) == 2 and a[0]["status"] == "answered")
    await ask(server, token, "@owner and now, again?", thread_id)
    rows = await answers(server, lambda a: len(a) == 3 and a[0]["status"] == "escalated")
    assert "2 times" in rows[0]["reason"]
    assert len(fake.requests) == 2  # the third never reached the API

    # Handing a task to the owner is already in Needs you; it isn't a question to screen.
    async with server.client(token) as ac:
        r = await ac.post("/api/v1/tasks", json={"title": "Sign off the copy", "thread_id": thread_id})
        assert r.status_code == 201, r.text
        task = r.json()
        r = await ac.post(
            f"/api/v1/tasks/{task['id']}/handoff", json={"to": "owner", "note": "Copy is ready for @owner."}
        )
        assert r.status_code == 200, r.text
    await asyncio.sleep(0.3)
    assert len(await answers(server, lambda a: True)) == 3
