"""Who a mode is for, and how much it does on its own.

A profile (student, trades, quant...) is a starting point, not a cage: picking one adds a couple of starter
playbooks and standing orders (skipped if you already have them), suggests a digest hour, and puts the
connections that kind of work uses first. Nothing is removed when you switch.

Autonomy is a dial with three stops. It changes real behaviour, nothing cosmetic:

- ask:     Backbone never answers for you, agents' posts to Slack or Teams wait for you, no nudges.
- routine: routine questions your standing orders settle get answered (with an undo); an agent that goes
           quiet on a task gets one nudge, at the point its own history says it should have finished.
- more:    the same, nudging sooner (at the agent's median time) and up to three times.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from backbone.config import Settings
from backbone.db.models import ContextEntry, Workspace
from backbone.schemas import PlaybookIn, StepIn
from backbone.services import answers as answers_svc
from backbone.services import context as context_svc
from backbone.services import playbooks as playbooks_svc
from backbone.services.errors import Invalid, NotFound
from backbone.services.events import Event, emit

AUTONOMY = {
    "ask": "Ask me first",
    "routine": "Handle the routine",
    "more": "Run with it",
}
DEFAULT_AUTONOMY = "routine"


def _s(key: str, title: str, role: str, out: str, desc: str = "", after: tuple[str, ...] = ()) -> StepIn:
    return StepIn(key=key, title=title, role=role, after=list(after), required_output=out, description=desc)


@dataclass(frozen=True)
class Profile:
    id: str
    label: str
    blurb: str
    connections: tuple[str, ...]  # integration kinds to show first
    orders: tuple[tuple[str, str], ...] = ()  # (title, content) standing orders to start with
    playbooks: tuple[PlaybookIn, ...] = ()
    digest_hour: int = 8
    autonomy: str = DEFAULT_AUTONOMY
    tips: tuple[str, ...] = field(default=())


PROFILES: dict[str, Profile] = {
    p.id: p
    for p in [
        Profile(
            "student",
            "Student or researcher",
            "Papers, sources, studying, a thesis.",
            ("capture", "github", "slack"),
            orders=(
                ("Cite sources", "Link a source for every factual claim. Say so when you couldn't find one."),
                ("Flag guesses", "If you're not sure about something, say so plainly instead of guessing."),
            ),
            playbooks=(
                PlaybookIn(
                    name="Literature review",
                    description="Find the key papers, summarise what they agree and disagree on, list the gaps.",
                    steps=[
                        _s("search", "Find papers: {goal}", "researcher", "10-20 relevant papers with links."),
                        _s(
                            "read",
                            "Summarise: {goal}",
                            "researcher",
                            "What each paper found, in two lines, saved with share_context.",
                            after=("search",),
                        ),
                        _s(
                            "gaps",
                            "Gaps: {goal}",
                            "researcher",
                            "Where they agree, where they don't, and what nobody has looked at.",
                            after=("read",),
                        ),
                        _s("you", "Read it: {goal}", "owner", "", "Check it makes sense to you.", ("gaps",)),
                    ],
                ),
                PlaybookIn(
                    name="Study plan",
                    description="Turn a syllabus or exam into a week-by-week plan with practice questions.",
                    steps=[
                        _s("plan", "Plan: {goal}", "tutor", "A week-by-week plan, saved with share_context."),
                        _s(
                            "practice",
                            "Practice: {goal}",
                            "tutor",
                            "Ten practice questions with answers.",
                            after=("plan",),
                        ),
                    ],
                ),
            ),
            digest_hour=9,
            tips=("Send reading ideas from your phone.", "Try the Literature review playbook."),
        ),
        Profile(
            "trades",
            "Trades and field work",
            "Quotes, jobs, parts, invoices, mostly from your phone.",
            ("capture", "outlook", "teams"),
            orders=(
                ("Keep it short", "I read this on a job site. Short answers, numbers first, no fluff."),
                ("Money in plain dollars", "Show prices and totals in dollars, with tax called out separately."),
            ),
            playbooks=(
                PlaybookIn(
                    name="Quote to invoice",
                    description="Write the quote, plan the job, and draft the invoice when it's done.",
                    steps=[
                        _s("quote", "Quote: {goal}", "office", "A quote with parts, labour and total."),
                        _s("ok", "Approve the quote: {goal}", "owner", "", "Check the numbers.", ("quote",)),
                        _s(
                            "plan", "Job plan: {goal}", "office", "Parts list and the steps for the job.", after=("ok",)
                        ),
                        _s("invoice", "Invoice: {goal}", "office", "The invoice, ready to send.", after=("plan",)),
                    ],
                ),
            ),
            digest_hour=6,
            tips=("Add the phone page to your home screen.", "Send a voice-to-text note and an agent picks it up."),
        ),
        Profile(
            "quant",
            "Trading and finance",
            "Research, backtests, risk, morning notes.",
            ("teams", "outlook", "slack", "github", "snowflake", "databricks"),
            orders=(
                ("No live trades", "Never place, change or recommend a live trade without my explicit sign-off."),
                ("Show your work", "Give data sources, date ranges and assumptions for every number."),
            ),
            playbooks=(
                PlaybookIn(
                    name="Research to backtest",
                    description="Write the hypothesis, backtest it honestly, and have someone poke holes in it.",
                    steps=[
                        _s(
                            "idea",
                            "Hypothesis: {goal}",
                            "researcher",
                            "The hypothesis, the data, and what would disprove it.",
                        ),
                        _s(
                            "test",
                            "Backtest: {goal}",
                            "researcher",
                            "Results with costs and slippage, out-of-sample, and the code.",
                            after=("idea",),
                        ),
                        _s(
                            "review",
                            "Poke holes: {goal}",
                            "reviewer",
                            "Look-ahead, survivorship, overfitting: what's wrong with it.",
                            after=("test",),
                        ),
                        _s("you", "Decide: {goal}", "owner", "", "Go or no go.", ("review",)),
                    ],
                ),
            ),
            digest_hour=6,
            autonomy="ask",
            tips=("Turn on approval before agents post to Teams.", "Try the Research to backtest playbook."),
        ),
        Profile(
            "software",
            "Software",
            "Features, bugs, reviews, releases.",
            ("github", "azure_devops", "slack", "teams"),
            orders=(("Tests with fixes", "Every bug fix comes with a test that fails without it."),),
            digest_hour=9,
            tips=("Connect GitHub so pull requests land in threads.", "Try the Ship a feature playbook."),
        ),
        Profile(
            "business",
            "Business and ops",
            "Customers, email drafts, the weekly numbers.",
            ("outlook", "teams", "slack", "capture"),
            orders=(("Drafts, not sends", "Draft customer emails for me to send. Never send them yourself."),),
            playbooks=(
                PlaybookIn(
                    name="Weekly numbers",
                    description="Pull the week's numbers, explain what moved, and flag anything odd.",
                    steps=[
                        _s("pull", "Numbers: {goal}", "analyst", "The table, with last week next to it."),
                        _s(
                            "why",
                            "What moved: {goal}",
                            "analyst",
                            "Three lines on what changed and why.",
                            after=("pull",),
                        ),
                    ],
                ),
            ),
            digest_hour=8,
        ),
        Profile(
            "personal",
            "Just me",
            "Life admin, side projects, ideas.",
            ("capture", "slack"),
            digest_hour=9,
            autonomy="routine",
        ),
    ]
}


def settings_of(ws: Workspace) -> dict[str, Any]:
    return dict(ws.settings or {})


def autonomy_of(ws: Workspace | None) -> str:
    level = settings_of(ws).get("autonomy") if ws is not None else None
    return level if level in AUTONOMY else DEFAULT_AUTONOMY


def describe(ws: Workspace) -> dict[str, Any]:
    o = settings_of(ws)
    profile = PROFILES.get(o.get("profile") or "")
    return {
        "profile": profile.id if profile else None,
        "profile_label": profile.label if profile else None,
        "autonomy": autonomy_of(ws),
        "connections_first": list(profile.connections) if profile else [],
        "tips": list(profile.tips) if profile else [],
        "digest_hour": profile.digest_hour if profile else None,
    }


def catalogue() -> dict[str, Any]:
    return {
        "profile_options": [{"id": p.id, "label": p.label, "blurb": p.blurb} for p in PROFILES.values()],
        "autonomy_options": [{"id": k, "label": v} for k, v in AUTONOMY.items()],
    }


async def _mode(session: AsyncSession, ws: str) -> Workspace:
    mode = await session.get(Workspace, ws)
    if mode is None:
        raise NotFound(f"Mode '{ws}' not found.")
    return mode


async def set_autonomy(session: AsyncSession, settings: Settings, ws: str, level: str) -> dict[str, Any]:
    if level not in AUTONOMY:
        raise Invalid(f"autonomy is one of {', '.join(AUTONOMY)}.")
    mode = await _mode(session, ws)
    mode.settings = {**settings_of(mode), "autonomy": level}
    # Auto-answers follow the dial. They also need an Anthropic key; without one they stay off quietly.
    await answers_svc.set_enabled(session, settings, ws, level != "ask")
    emit(session, Event("mode.updated", ws, {"autonomy": level}))
    return describe(mode)


async def apply_profile(session: AsyncSession, settings: Settings, ws: str, profile_id: str) -> dict[str, Any]:
    """Pick who this mode is for. Adds the profile's starters you don't already have; removes nothing."""
    profile = PROFILES.get(profile_id)
    if profile is None:
        raise Invalid(f"profile is one of {', '.join(PROFILES)}.")
    mode = await _mode(session, ws)
    first_time = not settings_of(mode).get("profile")
    mode.settings = {**settings_of(mode), "profile": profile.id}
    added: list[str] = []
    owner = answers_svc.owner_in(ws)
    for title, content in profile.orders:
        key = f"starter/{profile.id}/{playbooks_svc.slugify(title)}"
        if await _has_key(session, ws, key):
            continue
        await context_svc.share_context(
            session, owner, content, key=key, title=title, tags=[answers_svc.STANDING_TAG, "starter"]
        )
        added.append(title)
    have = {p.name for p in (await playbooks_svc.list_playbooks(session, ws)).playbooks}
    for pb in profile.playbooks:
        if pb.name not in have:
            await playbooks_svc.save_playbook(session, ws, pb)
            added.append(pb.name)
    if first_time and "autonomy" not in settings_of(mode):
        await set_autonomy(session, settings, ws, profile.autonomy)
    emit(session, Event("mode.updated", ws, {"profile": profile.id}))
    return {**describe(mode), "added": added}


async def _has_key(session: AsyncSession, ws: str, key: str) -> bool:
    from sqlalchemy import select

    q = select(ContextEntry.id).where(
        ContextEntry.workspace_id == ws, ContextEntry.scope == "global", ContextEntry.key == key
    )
    return (await session.scalar(q)) is not None
