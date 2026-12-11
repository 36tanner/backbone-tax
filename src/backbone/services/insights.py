"""Light predictions from your own history. Nothing leaves the server and nothing is a black box: every
number comes with how many past cases it's based on, and with too little history it says so instead of
guessing.

- How long an agent usually takes: median and 80th percentile from task start to done.
- Which in-progress tasks have gone quiet for longer than that agent's usual time.
- Who usually takes a task like this one: TF-IDF similarity against the tasks each agent finished.
- Where spend is heading: an exponentially weighted daily average, projected to the end of the month.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, Task, TaskEvent, UsageRecord, Workspace, utcnow
from backbone.schemas import OWNER_ID
from backbone.services import usage as usage_svc

HISTORY_DAYS = 120
MIN_SAMPLES = 5
FALLBACK_QUIET_HOURS = 24.0
MIN_QUIET_HOURS = 2.0
MAX_QUIET_HOURS = 72.0


def percentile(values: list[float], q: float) -> float:
    """Nearest-rank percentile; q in [0, 1]."""
    ordered = sorted(values)
    if not ordered:
        return 0.0
    rank = max(1, math.ceil(q * len(ordered)))
    return ordered[rank - 1]


@dataclass
class Pace:
    agent: str
    samples: int
    median_hours: float
    p80_hours: float

    @property
    def enough(self) -> bool:
        return self.samples >= MIN_SAMPLES

    def out(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "samples": self.samples,
            "median_hours": round(self.median_hours, 2),
            "p80_hours": round(self.p80_hours, 2),
            "enough": self.enough,
        }


async def _started(session: AsyncSession, task_ids: list[int]) -> dict[int, datetime]:
    """When each task was first picked up (claimed, or moved to in progress)."""
    if not task_ids:
        return {}
    q = (
        select(TaskEvent.task_id, func.min(TaskEvent.created_at))
        .where(
            TaskEvent.task_id.in_(task_ids),
            ((TaskEvent.type == "claim") | ((TaskEvent.type == "status") & (TaskEvent.to_value == "in_progress"))),
        )
        .group_by(TaskEvent.task_id)
    )
    return {tid: at for tid, at in (await session.execute(q)).all()}


async def paces(session: AsyncSession, ws: str) -> dict[str, Pace]:
    """Per agent: how long its finished tasks took, from pick-up (or creation) to done."""
    since = utcnow() - timedelta(days=HISTORY_DAYS)
    rows = list(
        (
            await session.execute(
                select(Task.id, Task.owner_id, Task.created_at, Task.completed_at)
                .where(
                    Task.workspace_id == ws,
                    Task.status == "done",
                    Task.completed_at.is_not(None),
                    Task.completed_at >= since,
                    Task.owner_id.is_not(None),
                    Task.owner_id != OWNER_ID,
                )
                .limit(5000)
            )
        ).all()
    )
    started = await _started(session, [r[0] for r in rows])
    hours: dict[str, list[float]] = defaultdict(list)
    for tid, owner, created, completed in rows:
        start = started.get(tid) or created
        h = (completed - start).total_seconds() / 3600
        if h >= 0:
            hours[owner].append(h)
    return {a: Pace(a, len(v), percentile(v, 0.5), percentile(v, 0.8)) for a, v in hours.items()}


def quiet_limit(pace: Pace | None, autonomy: str = "routine") -> tuple[float, str]:
    """How long a task can go without an update before it counts as stalled, and why."""
    if pace is None or not pace.enough:
        return FALLBACK_QUIET_HOURS, "no update in a day"
    usual = pace.median_hours if autonomy == "more" else pace.p80_hours
    limit = min(MAX_QUIET_HOURS, max(MIN_QUIET_HOURS, usual))
    typical = f"@{pace.agent} usually finishes in {_hours(pace.median_hours)}"
    if autonomy != "more" and round(pace.p80_hours) > round(pace.median_hours):
        typical += f", {_hours(pace.p80_hours)} on a slow one"
    return limit, f"{typical} ({pace.samples} tasks)"


def _hours(h: float) -> str:
    if h < 1:
        return f"{max(1, round(h * 60))} min"
    if h < 36:
        return f"{round(h)}h" if h >= 2 else f"{h:.1f}h".replace(".0h", "h")
    return f"{round(h / 24)} days"


def stalled(
    tasks: list[Any], pace_by_agent: dict[str, Pace], now: datetime, autonomy: str = "routine"
) -> list[tuple[Any, str, float]]:
    """In-progress tasks (agents', not yours) quiet for longer than that agent's usual time:
    (task, reason, hours quiet)."""
    out = []
    for t in tasks:
        if t.status != "in_progress" or not t.owner or t.owner == OWNER_ID:
            continue
        quiet = (now - t.updated_at).total_seconds() / 3600
        limit, why = quiet_limit(pace_by_agent.get(t.owner), autonomy)
        if quiet > limit:
            out.append((t, f"No update in {_hours(quiet)}; {why}.", round(quiet, 1)))
    return out


def eta(task: Task, pace: Pace | None, started: datetime | None, now: datetime) -> dict[str, Any] | None:
    if task.status not in ("todo", "in_progress") or pace is None or not pace.enough:
        return None
    start = started or task.created_at
    expected = start + timedelta(hours=pace.median_hours)
    late_after = start + timedelta(hours=max(pace.p80_hours, 0.25))  # never 'late' within 15 minutes
    return {
        "expected_at": expected,
        "late": task.status == "in_progress" and now > late_after,
        "why": f"@{pace.agent} usually taking {_hours(pace.median_hours)} over {pace.samples} tasks",
    }


async def task_eta(session: AsyncSession, ws: str, task: Task) -> dict[str, Any] | None:
    if not task.owner_id or task.owner_id == OWNER_ID:
        return None
    pace = (await paces(session, ws)).get(task.owner_id)
    started = (await _started(session, [task.id])).get(task.id)
    return eta(task, pace, started, utcnow())


# ---- who usually takes this --------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9][a-z0-9+#.-]{1,30}")
_STOP_WORDS = (
    "the a an and or for to of in on at by with from into this that these those is are be it its as do make "
    "add fix new our your my we you i me please can could should would will just about up out get"
)
_STOP = frozenset(_STOP_WORDS.split(" "))


def tokens(text: str) -> list[str]:
    return [w.strip(".-") for w in _WORD.findall(text.lower()) if w not in _STOP and len(w.strip(".-")) > 1]


def _vector(words: list[str], idf: dict[str, float]) -> dict[str, float]:
    tf = Counter(words)
    vec = {w: (1 + math.log(c)) * idf.get(w, 0.0) for w, c in tf.items()}
    norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
    return {w: v / norm for w, v in vec.items()}


async def suggest_owner(session: AsyncSession, ws: str, text: str, limit: int = 3) -> dict[str, Any]:
    """Agents who finished tasks most like this one. Needs a few finished tasks to say anything."""
    query = tokens(text)
    if not query:
        return {"suggestions": [], "based_on": 0}
    agents = {
        a.id: a.name
        for a in await session.scalars(
            select(Agent).where(Agent.workspace_id == ws, Agent.kind == "agent", Agent.is_active.is_(True))
        )
    }
    rows = list(
        (
            await session.execute(
                select(Task.owner_id, Task.title, Task.description)
                .where(Task.workspace_id == ws, Task.status == "done", Task.owner_id.in_(list(agents)))
                .order_by(Task.completed_at.desc())
                .limit(2000)
            )
        ).all()
    )
    if len(rows) < MIN_SAMPLES:
        return {"suggestions": [], "based_on": len(rows)}
    docs = [(owner, tokens(f"{title} {title} {(desc or '')[:400]}")) for owner, title, desc in rows]
    df: Counter[str] = Counter()
    for _, words in docs:
        df.update(set(words))
    n = len(docs)
    idf = {w: math.log((1 + n) / (1 + c)) + 1 for w, c in df.items()}
    q = _vector(query, idf)
    sims: dict[str, list[float]] = defaultdict(list)
    for owner, words in docs:
        d = _vector(words, idf)
        sims[owner].append(sum(v * d.get(w, 0.0) for w, v in q.items()))
    scored = []
    for owner, values in sims.items():
        similar = [s for s in values if s >= 0.2]
        if not similar:
            continue
        top = sorted(values, reverse=True)[:3]
        scored.append((sum(top) / len(top), owner, len(similar)))
    scored.sort(reverse=True)
    return {
        "suggestions": [
            {"agent": owner, "name": agents.get(owner, owner), "similar": count, "score": round(score, 3)}
            for score, owner, count in scored[:limit]
        ],
        "based_on": n,
    }


# ---- spend -------------------------------------------------------------------------------------------


async def spend_forecast(session: AsyncSession, ws: str, now: datetime | None = None) -> dict[str, Any]:
    """Daily spend over the last 28 days, an EWMA pace, and where the month lands at that pace."""
    now = now or utcnow()
    start = (now - timedelta(days=27)).replace(hour=0, minute=0, second=0, microsecond=0)
    table = await usage_svc.price_table(session, ws)
    daily: dict[str, float] = defaultdict(float)
    q = select(UsageRecord).where(UsageRecord.workspace_id == ws, UsageRecord.created_at >= start)
    for r in await session.scalars(q):
        daily[r.created_at.date().isoformat()] += usage_svc._cost(r, usage_svc.price_for(r.model, table)) or 0.0
    days = [(start + timedelta(days=i)).date().isoformat() for i in range(28)]
    series = [daily.get(d, 0.0) for d in days]
    active = sum(1 for v in series if v > 0)
    pace = 0.0
    for v in series[:-1]:  # today isn't over yet
        pace = 0.3 * v + 0.7 * pace
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    next_month = (month_start + timedelta(days=32)).replace(day=1)
    month_to_date = sum(daily.get(d, 0.0) for d in days if d >= month_start.date().isoformat())
    days_left = (next_month - now).total_seconds() / 86400
    mode = await session.get(Workspace, ws)
    budget = mode.daily_budget_usd if mode else None
    return {
        "daily": [{"day": d, "usd": round(v, 4)} for d, v in zip(days, series, strict=True)],
        "pace_per_day": round(pace, 4),
        "month_to_date": round(month_to_date, 4),
        "month_projected": round(month_to_date + pace * days_left, 2),
        "active_days": active,
        "enough": active >= 3,
        "budget_per_day": budget,
        "near_budget": bool(budget and pace >= 0.8 * budget),
    }
