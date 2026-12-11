"""The usage ledger: what agents spent, where it came from, and what it cost.

Three sources feed it: wake-up runs here (exact token counts from the provider), agents reporting
over the API, and OpenTelemetry metrics (Claude Code exports token and cost counters natively).

Costs are estimates at list prices unless the agent reported its own (Claude Code reports cost in
USD). Built-in prices cover Claude models only; anything else is counted in tokens and listed as
unpriced until the owner sets a price. No made-up numbers: savings shown are only what prompt
caching measurably saved.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, AgentRun, ModelPrice, Task, Thread, UsageRecord, Workspace, utcnow
from backbone.schemas import PriceIn, PriceOut, UsageIn, UsageRow, UsageSummary, UsageTotals
from backbone.services.errors import Invalid, NotFound

PRICES_AS_OF = "2026-11"
DAY = timedelta(hours=24)
MILLION = 1_000_000

# List prices in USD per million tokens: input, output, cache read, cache write (5-minute writes are
# 1.25x input; reads are 0.1x input except where Anthropic lists a different rate).
_P = tuple[float, float, float, float]
DEFAULT_PRICES: dict[str, _P] = {
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0),
    "claude-mythos-5-2": (8.0, 40.0, 0.20, 10.0),
    "claude-fable-5-1": (10.0, 50.0, 1.0, 12.5),
    "claude-mythos-5-1": (10.0, 50.0, 1.0, 12.5),
    "claude-fable-5": (10.0, 50.0, 1.0, 12.5),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0),
    "claude-opus-5": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-8": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-7": (5.0, 25.0, 0.50, 6.25),
    "claude-opus-4-6": (5.0, 25.0, 0.50, 6.25),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.5),
    "claude-sonnet-5": (2.0, 10.0, 0.20, 2.5),
    "claude-sonnet-4-6": (3.0, 15.0, 0.30, 3.75),
    "claude-haiku-5-5": (0.10, 0.50, 0.01, 0.125),
    "claude-haiku-4-5": (1.0, 5.0, 0.10, 1.25),
}


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    cache_read: float
    cache_write: float
    custom: bool = False

    def cost(self, i: int, o: int, cr: int, cw: int) -> float:
        return (i * self.input + o * self.output + cr * self.cache_read + cw * self.cache_write) / MILLION

    def cache_saving(self, cache_read_tokens: int) -> float:
        return cache_read_tokens * max(0.0, self.input - self.cache_read) / MILLION


def normalize(model: str) -> str:
    """claude-sonnet-5-5[1m], anthropic.claude-opus-5-5, claude-x-20250101 -> the plain model id."""
    m = model.strip().lower()
    m = re.sub(r"\[.*?\]$", "", m)
    m = re.sub(r"^(?:[a-z]+\.)?anthropic\.", "", m)
    m = re.sub(r"(@|-)20\d{6}$", "", m)
    return m


async def price_table(session: AsyncSession, ws: str) -> dict[str, Price]:
    table = {model: Price(*p) for model, p in DEFAULT_PRICES.items()}
    for row in await session.scalars(select(ModelPrice).where(ModelPrice.workspace_id == ws)):
        table[row.model] = Price(row.input, row.output, row.cache_read, row.cache_write, custom=True)
    return table


def price_for(model: str, table: dict[str, Price]) -> Price | None:
    return table.get(model) or table.get(normalize(model)) if model else None


# ---- recording ------------------------------------------------------------------------------------


async def _check_refs(session: AsyncSession, ws: str, task_id: int | None, thread_id: int | None) -> None:
    if task_id is not None:
        task = await session.get(Task, task_id)
        if task is None or task.workspace_id != ws:
            raise NotFound(f"No task #{task_id}.")
    if thread_id is not None:
        thread = await session.get(Thread, thread_id)
        if thread is None or thread.workspace_id != ws:
            raise NotFound(f"No thread #{thread_id}.")


async def report(session: AsyncSession, ws: str, agent_id: str, body: UsageIn) -> tuple[int, bool]:
    """An agent reports tokens it spent elsewhere. Returns (record id, was it a duplicate)."""
    if body.idempotency_key:
        existing = await session.scalar(
            select(UsageRecord).where(
                UsageRecord.workspace_id == ws,
                UsageRecord.agent_id == agent_id,
                UsageRecord.idempotency_key == body.idempotency_key,
            )
        )
        if existing:
            return existing.id, True
    await _check_refs(session, ws, body.task_id, body.thread_id)
    rec = UsageRecord(
        workspace_id=ws,
        agent_id=agent_id,
        source="report",
        model=body.model.strip(),
        task_id=body.task_id,
        thread_id=body.thread_id,
        input_tokens=body.input_tokens,
        output_tokens=body.output_tokens,
        cache_read_tokens=body.cache_read_tokens,
        cache_write_tokens=body.cache_write_tokens,
        cost_usd=body.cost_usd,
        idempotency_key=body.idempotency_key,
    )
    session.add(rec)
    await session.flush()
    return rec.id, False


def from_run(session: AsyncSession, run: AgentRun) -> None:
    """Ledger entry for a finished wake-up run that spent tokens."""
    if not (run.input_tokens or run.output_tokens or run.cache_read_tokens or run.cache_write_tokens):
        return
    session.add(
        UsageRecord(
            workspace_id=run.workspace_id,
            agent_id=run.agent_id,
            source="run",
            model=run.model,
            run_id=run.id,
            task_id=run.task_id,
            thread_id=(run.thread_ids or [None])[0],
            input_tokens=run.input_tokens,
            output_tokens=run.output_tokens,
            cache_read_tokens=run.cache_read_tokens,
            cache_write_tokens=run.cache_write_tokens,
        )
    )


# ---- OpenTelemetry (OTLP/HTTP JSON) ---------------------------------------------------------------

TOKEN_METRIC = "claude_code.token.usage"  # noqa: S105 (a metric name)
COST_METRIC = "claude_code.cost.usage"
TOKEN_TYPES = {"input": "input", "output": "output", "cacheRead": "cache_read", "cacheCreation": "cache_write"}
CUMULATIVE = 2


def _attr_value(v: dict[str, Any]) -> Any:
    for key in ("stringValue", "intValue", "doubleValue", "boolValue"):
        if key in v:
            return v[key]
    return None


def _point_value(p: dict[str, Any]) -> float:
    if "asDouble" in p:
        return float(p["asDouble"] or 0)
    return float(int(p.get("asInt") or 0))  # int64 arrives as a JSON string


def parse_otlp(payload: dict[str, Any], series: dict[tuple[Any, ...], float], who: str) -> dict[str, dict[str, float]]:
    """Totals per model from one export: {model: {input, output, cache_read, cache_write, cost}}.

    Delta temporality (Claude Code's default) adds up as is. Cumulative series are turned into
    deltas against the last value seen for that series, kept in `series` between exports.
    """
    out: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for rm in payload.get("resourceMetrics") or []:
        for sm in rm.get("scopeMetrics") or []:
            for metric in sm.get("metrics") or []:
                name = metric.get("name")
                if name not in (TOKEN_METRIC, COST_METRIC):
                    continue
                data = metric.get("sum") or metric.get("gauge") or {}
                cumulative = data.get("aggregationTemporality") == CUMULATIVE
                for point in data.get("dataPoints") or []:
                    attrs = {a.get("key"): _attr_value(a.get("value") or {}) for a in point.get("attributes") or []}
                    model = str(attrs.get("model") or "")[:64]
                    field = "cost" if name == COST_METRIC else TOKEN_TYPES.get(str(attrs.get("type")))
                    if field is None:
                        continue
                    value = _point_value(point)
                    if cumulative:
                        key = (who, name, tuple(sorted((k, str(v)) for k, v in attrs.items())))
                        previous = series.get(key, 0.0)
                        series[key] = value
                        value = value - previous if value >= previous else value  # a reset starts over
                    if value > 0:
                        out[model][field] += value
    return out


async def ingest_otlp(
    session: AsyncSession, ws: str, agent_id: str, payload: dict[str, Any], series: dict[tuple[Any, ...], float]
) -> int:
    """Fold one OTLP export into this hour's row per model. Returns how many models it touched."""
    totals = parse_otlp(payload, series, f"{ws}/{agent_id}")
    hour = utcnow().replace(minute=0, second=0, microsecond=0)
    for model, t in totals.items():
        row = await session.scalar(
            select(UsageRecord).where(
                UsageRecord.workspace_id == ws,
                UsageRecord.agent_id == agent_id,
                UsageRecord.source == "otel",
                UsageRecord.model == model,
                UsageRecord.created_at >= hour,
                UsageRecord.created_at < hour + timedelta(hours=1),
            )
        )
        if row is None:
            row = UsageRecord(workspace_id=ws, agent_id=agent_id, source="otel", model=model, created_at=hour)
            row.input_tokens = row.output_tokens = row.cache_read_tokens = row.cache_write_tokens = 0
            session.add(row)
        row.input_tokens += int(t.get("input", 0))
        row.output_tokens += int(t.get("output", 0))
        row.cache_read_tokens += int(t.get("cache_read", 0))
        row.cache_write_tokens += int(t.get("cache_write", 0))
        if t.get("cost"):
            row.cost_usd = (row.cost_usd or 0.0) + t["cost"]
    await session.flush()
    return len(totals)


# ---- prices and budget ----------------------------------------------------------------------------


async def list_prices(session: AsyncSession, ws: str) -> list[PriceOut]:
    table = await price_table(session, ws)
    return [PriceOut(model=m, **p.__dict__) for m, p in sorted(table.items())]


async def set_price(session: AsyncSession, ws: str, body: PriceIn) -> PriceOut:
    model = body.model.strip()
    if not model:
        raise Invalid("Give the model id.")
    row = await session.get(ModelPrice, (ws, model))
    if row is None:
        row = ModelPrice(workspace_id=ws, model=model)
        session.add(row)
    row.input, row.output, row.cache_read, row.cache_write = body.input, body.output, body.cache_read, body.cache_write
    row.updated_at = utcnow()
    await session.flush()
    return PriceOut(
        model=model,
        input=row.input,
        output=row.output,
        cache_read=row.cache_read,
        cache_write=row.cache_write,
        custom=True,
    )


async def reset_price(session: AsyncSession, ws: str, model: str) -> None:
    row = await session.get(ModelPrice, (ws, model))
    if row is None:
        raise NotFound(f"No custom price for {model}.")
    await session.delete(row)


async def set_budget(session: AsyncSession, ws: str, daily_usd: float | None) -> float | None:
    workspace = await session.get(Workspace, ws)
    if workspace is None:
        raise NotFound(f"No mode '{ws}'.")
    workspace.daily_budget_usd = daily_usd or None
    return workspace.daily_budget_usd


def _cost(rec: Any, price: Price | None) -> float | None:
    if rec.cost_usd is not None:
        return float(rec.cost_usd)
    if price is None:
        return None
    return price.cost(rec.input_tokens, rec.output_tokens, rec.cache_read_tokens, rec.cache_write_tokens)


async def spend_since(session: AsyncSession, ws: str, since: timedelta, agent_id: str | None = None) -> float:
    """Estimated USD spent in the window (priced and reported usage; unpriced tokens count as zero)."""
    q = select(UsageRecord).where(UsageRecord.workspace_id == ws, UsageRecord.created_at >= utcnow() - since)
    if agent_id:
        q = q.where(UsageRecord.agent_id == agent_id)
    table = await price_table(session, ws)
    return sum(_cost(r, price_for(r.model, table)) or 0.0 for r in await session.scalars(q))


# ---- summary --------------------------------------------------------------------------------------


class _Acc:
    def __init__(self) -> None:
        self.t = UsageTotals()
        self.runs = 0

    def add(self, rec: Any, price: Price | None) -> None:
        t = self.t
        t.input_tokens += rec.input_tokens
        t.output_tokens += rec.output_tokens
        t.cache_read_tokens += rec.cache_read_tokens
        t.cache_write_tokens += rec.cache_write_tokens
        cost = _cost(rec, price)
        if cost is None:
            t.unpriced_tokens += rec.input_tokens + rec.output_tokens + rec.cache_read_tokens + rec.cache_write_tokens
        else:
            t.cost_usd += cost
        if price is not None:
            t.cache_saved_usd += price.cache_saving(rec.cache_read_tokens)
        if rec.source == "run":
            self.runs += 1

    def row(self, key: str, label: str = "") -> UsageRow:
        return UsageRow(key=key, label=label, runs=self.runs, **self.t.model_dump())


def _rows(accs: dict[Any, _Acc], labels: dict[Any, str], limit: int | None = None) -> list[UsageRow]:
    rows = [acc.row(str(k), labels.get(k, "")) for k, acc in accs.items()]
    rows.sort(key=lambda r: (r.cost_usd, r.input_tokens + r.output_tokens + r.cache_read_tokens), reverse=True)
    return rows[:limit] if limit else rows


async def _titles(session: AsyncSession, model: Any, ids: Iterable[int]) -> dict[int, str]:
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    rows = await session.execute(select(model.id, model.title).where(model.id.in_(ids)))
    return {i: t for i, t in rows}


async def summary(session: AsyncSession, ws: str, days: int) -> UsageSummary:
    since = utcnow() - timedelta(days=days)
    table = await price_table(session, ws)
    records = (
        await session.scalars(
            select(UsageRecord).where(UsageRecord.workspace_id == ws, UsageRecord.created_at >= since)
        )
    ).all()
    total, by_agent, by_model, by_day, by_task = (
        _Acc(),
        defaultdict(_Acc),
        defaultdict(_Acc),
        defaultdict(_Acc),
        defaultdict(_Acc),
    )
    unpriced: set[str] = set()
    day_cutoff = utcnow() - DAY
    last_24h = 0.0
    for r in records:
        price = price_for(r.model, table)
        if price is None and r.cost_usd is None:
            unpriced.add(r.model or "(no model given)")
        for acc in (total, by_agent[r.agent_id], by_model[r.model or ""], by_day[r.created_at.date().isoformat()]):
            acc.add(r, price)
        if r.task_id is not None:
            by_task[r.task_id].add(r, price)
        if r.created_at >= day_cutoff:
            last_24h += _cost(r, price) or 0.0

    today = utcnow().date()
    for n in range(days):
        by_day[(today - timedelta(days=n)).isoformat()]  # touch every day so the chart has no gaps
    names = dict((await session.execute(select(Agent.id, Agent.name).where(Agent.workspace_id == ws))).all())
    task_titles = await _titles(session, Task, by_task.keys())
    statuses = await session.execute(
        select(AgentRun.status, func.count(AgentRun.id))
        .where(AgentRun.workspace_id == ws, AgentRun.created_at >= since)
        .group_by(AgentRun.status)
    )
    workspace = await session.get(Workspace, ws)
    return UsageSummary(
        days=days,
        since=since,
        totals=total.t,
        by_day=sorted((acc.row(day) for day, acc in by_day.items()), key=lambda r: r.key),
        by_agent=_rows(by_agent, names),
        by_model=_rows(by_model, {}),
        by_task=_rows(by_task, task_titles, limit=10),
        runs={status: count for status, count in statuses},
        unpriced_models=sorted(unpriced),
        daily_budget_usd=workspace.daily_budget_usd if workspace else None,
        last_24h_usd=last_24h,
        prices_as_of=PRICES_AS_OF,
    )
