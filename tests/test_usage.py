"""The usage ledger: reports, OpenTelemetry metrics, run usage, prices and budgets."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from backbone.config import Settings
from backbone.services.usage import normalize
from tests.conftest import Server
from tests.test_dispatch import Fake, _chat_reply, finished, runs


@pytest.fixture
def settings(settings: Settings) -> Settings:
    settings.wake_debounce_seconds = 0.1
    return settings


@pytest.fixture
def fake() -> Iterator[Fake]:
    f = Fake()
    yield f
    f.httpd.shutdown()


def test_model_ids_are_normalized() -> None:
    assert normalize("claude-opus-5-5[1m]") == "claude-opus-5-5"
    assert normalize("us.anthropic.claude-sonnet-5-5") == "claude-sonnet-5-5"
    assert normalize("claude-haiku-4-5-20251001") == "claude-haiku-4-5"


async def test_reports_prices_and_summary(server: Server) -> None:
    token = await server.add_agent("claude-code")
    grok = await server.add_agent("grok")
    async with server.client(token) as c:
        body = {
            "model": "claude-opus-5-5",
            "input_tokens": 1_000_000,
            "output_tokens": 100_000,
            "cache_read_tokens": 2_000_000,
            "cache_write_tokens": 0,
            "idempotency_key": "s1",
        }
        r = await c.post("/api/v1/usage", json=body)
        assert r.status_code == 201 and r.json()["duplicate"] is False
        r = await c.post("/api/v1/usage", json=body)
        assert r.json()["duplicate"] is True
        # A reported cost wins over the estimate.
        await c.post("/api/v1/usage", json={"model": "claude-sonnet-5", "input_tokens": 10, "cost_usd": 1.25})
        assert (await c.post("/api/v1/usage", json={"model": "x", "task_id": 999})).status_code == 404
        assert (await c.get("/api/v1/usage")).status_code == 403  # agents report; only the owner reads
    async with server.client(grok) as c:
        await c.post("/api/v1/usage", json={"model": "grok-9", "input_tokens": 5000, "output_tokens": 500})

    async with server.client() as c:
        u = (await c.get("/api/v1/usage", params={"days": 7})).json()
        t = u["totals"]
        # Opus 5.5: $4 in, $20 out, $0.20 cache read per million → 4 + 2 + 0.40, plus the reported 1.25.
        assert round(t["cost_usd"], 4) == 7.65
        assert round(t["cache_saved_usd"], 4) == 7.6  # 2M cache reads at (4 - 0.20) per million
        assert t["unpriced_tokens"] == 5500 and u["unpriced_models"] == ["grok-9"]
        assert len(u["by_day"]) == 7 and sum(d["cost_usd"] for d in u["by_day"]) == pytest.approx(7.65)
        agents = {a["key"]: a for a in u["by_agent"]}
        assert agents["grok"]["cost_usd"] == 0 and agents["grok"]["unpriced_tokens"] == 5500

        # Price grok and it counts.
        r = await c.put(
            "/api/v1/usage/prices",
            json={"model": "grok-9", "input": 3, "output": 15, "cache_read": 0.75, "cache_write": 3},
        )
        assert r.status_code == 200 and r.json()["custom"] is True
        u = (await c.get("/api/v1/usage")).json()
        assert u["unpriced_models"] == [] and round(u["totals"]["cost_usd"], 4) == round(7.65 + 0.015 + 0.0075, 4)
        prices = {p["model"]: p for p in (await c.get("/api/v1/usage/prices")).json()["prices"]}
        assert prices["claude-opus-5-5"]["custom"] is False and prices["grok-9"]["custom"] is True
        assert (await c.delete("/api/v1/usage/prices/grok-9")).status_code == 204
        assert (await c.delete("/api/v1/usage/prices/grok-9")).status_code == 404

        r = await c.put("/api/v1/usage/budget", json={"daily_usd": 5})
        assert r.json() == {"daily_usd": 5}
        u = (await c.get("/api/v1/usage")).json()
        assert u["daily_budget_usd"] == 5 and u["last_24h_usd"] == pytest.approx(7.65)


def _otlp(points: list[tuple[str, dict[str, str], float]], temporality: int = 1) -> dict:
    metrics: dict[str, list] = {}
    for name, attrs, value in points:
        point = {
            "attributes": [{"key": k, "value": {"stringValue": v}} for k, v in attrs.items()],
            "timeUnixNano": "1765400000000000000",
        }
        point["asDouble" if name.endswith("cost.usage") else "asInt"] = (
            value if name.endswith("cost.usage") else str(int(value))
        )
        metrics.setdefault(name, []).append(point)
    return {
        "resourceMetrics": [
            {
                "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
                "scopeMetrics": [
                    {
                        "scope": {"name": "com.anthropic.claude_code"},
                        "metrics": [
                            {
                                "name": n,
                                "unit": "x",
                                "sum": {"aggregationTemporality": temporality, "isMonotonic": True, "dataPoints": pts},
                            }
                            for n, pts in metrics.items()
                        ],
                    }
                ],
            }
        ]
    }


async def test_claude_code_opentelemetry_export(server: Server) -> None:
    token = await server.add_agent("claude-code")
    model = {"model": "claude-sonnet-5", "session.id": "abc"}
    export = _otlp(
        [
            ("claude_code.token.usage", {**model, "type": "input"}, 1200),
            ("claude_code.token.usage", {**model, "type": "output"}, 300),
            ("claude_code.token.usage", {**model, "type": "cacheRead"}, 50_000),
            ("claude_code.token.usage", {**model, "type": "cacheCreation"}, 2000),
            ("claude_code.cost.usage", model, 0.0321),
            ("claude_code.session.count", model, 1),
        ]
    )
    url = "/api/v1/otlp/v1/metrics"
    async with server.client(token) as c:
        r = await c.post(url, json=export)
        assert r.status_code == 200 and r.json() == {}
        await c.post(url, json=export)  # a second minute of delta usage folds into the same hour row
        r = await c.post(url, content=b"\x0a\x00", headers={"content-type": "application/x-protobuf"})
        assert r.status_code == 415 and "http/json" in r.json()["detail"]
    async with server.client("bb_nope") as c:
        assert (await c.post(url, json=export)).status_code == 401
    async with server.client() as c:
        u = (await c.get("/api/v1/usage")).json()
        t = u["totals"]
        assert (t["input_tokens"], t["output_tokens"], t["cache_read_tokens"], t["cache_write_tokens"]) == (
            2400,
            600,
            100_000,
            4000,
        )
        assert t["cost_usd"] == pytest.approx(0.0642)  # Claude Code's own cost, not our estimate
        assert u["by_model"][0]["key"] == "claude-sonnet-5" and u["by_agent"][0]["key"] == "claude-code"

    # Cumulative exports are turned into deltas.
    cumulative = [
        _otlp([("claude_code.token.usage", {**model, "session.id": "c", "type": "output"}, v)], temporality=2)
        for v in (100, 250)
    ]
    async with server.client(token) as c:
        for e in cumulative:
            await c.post(url, json=e)
    async with server.client() as c:
        assert (await c.get("/api/v1/usage")).json()["totals"]["output_tokens"] == 600 + 250


async def test_runs_land_in_the_ledger_and_budgets_stop_wake_ups(server: Server, fake: Fake) -> None:
    await server.add_agent("muse")
    async with server.client() as c:
        await c.put(
            "/api/v1/agents/muse/wake",
            json={"method": "openai", "provider": "ollama", "base_url": fake.url, "model": "local-model"},
        )
        await c.put(
            "/api/v1/usage/prices",
            json={"model": "local-model", "input": 1000, "output": 1000, "cache_read": 0, "cache_write": 0},
        )
        fake.replies = [_chat_reply("Backbone it is.")]
        r = await c.post(
            "/api/v1/tasks", json={"owner": "muse", "title": "Name the product", "required_output": "a name"}
        )
        assert r.status_code == 201, r.text
        task_id = r.json()["id"]
        await fake.wait_for(1)
        run = (await runs(server, "muse", finished(1)))[0]
        assert run["status"] == "done", run
        u = (await c.get("/api/v1/usage")).json()
        assert u["runs"] == {"done": 1}
        assert u["by_agent"][0]["runs"] == 1 and u["by_task"][0]["key"] == str(task_id)
        assert u["by_task"][0]["label"] == "Name the product"
        # 120 prompt tokens (100 cached, priced at 0) + 30 out at $1000/M = $0.05
        assert u["totals"]["cost_usd"] == pytest.approx(0.05)

        # Over its own budget: the next mention is skipped and says why.
        await c.put("/api/v1/agents/muse/wake", json={"daily_budget_usd": 0.01})
        r = await c.post("/api/v1/threads", json={"title": "More", "body": "@muse another one"})
        out = await runs(server, "muse", finished(2))
        assert out[0]["status"] == "skipped" and "budget" in out[0]["detail"] and "$0.05" in out[0]["detail"]

        # Same for the mode's budget.
        await c.put("/api/v1/agents/muse/wake", json={"daily_budget_usd": None})
        await c.put("/api/v1/usage/budget", json={"daily_usd": 0.02})
        await c.post(f"/api/v1/threads/{r.json()['thread_id']}/messages", json={"body": "@muse and again"})
        out = await runs(server, "muse", finished(3))
        assert out[0]["status"] == "skipped" and "This mode spent" in out[0]["detail"]
        assert len(fake.requests) == 1
