"""Playbooks: reusable chains of tasks. Running one opens a thread, starts the steps that wait on nothing,
and starts each later step as soon as the steps it waits on are done, with their outputs in its task.

Built-in playbooks live in code; the owner's own are rows in `playbooks`. A run keeps a snapshot of the
steps, so editing a playbook never changes a run that's already going.
"""

from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Playbook, PlaybookRun, PlaybookStep, Task, utcnow
from backbone.schemas import (
    CLOSED_STATUSES,
    OWNER_ID,
    Actor,
    PlaybookIn,
    PlaybookList,
    PlaybookOut,
    PlaybookRunList,
    PlaybookRunOut,
    RunIn,
    RunStepOut,
    StepIn,
)
from backbone.services import agents as agents_svc
from backbone.services import tasks as tasks_svc
from backbone.services import threads as threads_svc
from backbone.services.errors import Conflict, Invalid, NotFound
from backbone.services.events import Event, emit

OUTPUT_CHARS = 1500


def _step(key: str, title: str, role: str, out: str, desc: str = "", after: tuple[str, ...] = ()) -> StepIn:
    return StepIn(key=key, title=title, role=role, after=list(after), required_output=out, description=desc)


BUILTIN: dict[str, PlaybookIn] = {
    "ship-feature": PlaybookIn(
        name="Ship a feature",
        description="Spec it, build it, get it reviewed, and you sign it off.",
        steps=[
            _step(
                "spec",
                "Spec: {goal}",
                "builder",
                "The spec, saved with share_context: scope, approach, how it will be tested.",
                "Write a short spec. Ask the owner in the thread about anything you'd otherwise guess.",
            ),
            _step(
                "build",
                "Build: {goal}",
                "builder",
                "Link to the pull request, with tests passing.",
                "Build it to the spec.",
                ("spec",),
            ),
            _step(
                "review",
                "Review: {goal}",
                "reviewer",
                "Approved, or the changes needed (hand the task back to the builder for those).",
                "Review the pull request against the spec.",
                ("build",),
            ),
            _step("signoff", "Sign off: {goal}", "owner", "", "Check it does what you wanted.", ("review",)),
        ],
    ),
    "fix-bug": PlaybookIn(
        name="Fix a bug",
        description="Reproduce it, fix it with a regression test, and have someone else confirm.",
        steps=[
            _step(
                "reproduce",
                "Reproduce: {goal}",
                "fixer",
                "Steps that reproduce it, or why it can't be reproduced.",
            ),
            _step(
                "fix",
                "Fix: {goal}",
                "fixer",
                "Link to the pull request, with a test that fails without the fix.",
                after=("reproduce",),
            ),
            _step(
                "verify",
                "Verify: {goal}",
                "reviewer",
                "Confirmed fixed, or what's still broken.",
                "Follow the reproduction steps against the fix.",
                ("fix",),
            ),
        ],
    ),
    "research-brief": PlaybookIn(
        name="Research brief",
        description="Pin down the questions, research them, fact-check, and write a one-page brief.",
        steps=[
            _step(
                "questions",
                "Questions: {goal}",
                "researcher",
                "The three to five questions the brief must answer.",
                "Check with the owner in the thread if the questions aren't obvious.",
            ),
            _step(
                "research",
                "Research: {goal}",
                "researcher",
                "Findings with sources, saved with share_context.",
                after=("questions",),
            ),
            _step(
                "check",
                "Fact-check: {goal}",
                "checker",
                "What holds up, what doesn't, and what's missing.",
                after=("research",),
            ),
            _step(
                "brief",
                "Brief: {goal}",
                "researcher",
                "The one-page brief, saved with share_context.",
                after=("check",),
            ),
        ],
    ),
}


def slugify(text: str, limit: int = 40) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:limit].strip("-")


def _clean(body: PlaybookIn) -> PlaybookIn:
    """Keys filled and unique, roles tidy, and every step waits only on steps listed before it."""
    seen: list[str] = []
    steps: list[StepIn] = []
    for i, st in enumerate(body.steps, 1):
        key = slugify(st.key or st.title) or f"step-{i}"
        base, n = key, 2
        while key in seen:
            key, n = f"{base}-{n}", n + 1
        role = slugify(st.role, 40) or "owner"
        after = [a.strip() for a in st.after if a.strip()]
        for a in after:
            if a not in seen:
                raise Invalid(f"Step '{st.title}' waits on '{a}', which isn't a step listed before it.")
        steps.append(st.model_copy(update={"key": key, "role": role, "after": sorted(set(after), key=after.index)}))
        seen.append(key)
    return body.model_copy(update={"name": body.name.strip(), "steps": steps})


def _out(pid: str, body: PlaybookIn, builtin: bool) -> PlaybookOut:
    roles = list(dict.fromkeys(s.role for s in body.steps if s.role != OWNER_ID))
    return PlaybookOut(id=pid, builtin=builtin, roles=roles, **body.model_dump())


async def list_playbooks(session: AsyncSession, ws: str) -> PlaybookList:
    own = await session.scalars(select(Playbook).where(Playbook.workspace_id == ws).order_by(Playbook.name))
    return PlaybookList(
        playbooks=[_out(k, v, True) for k, v in BUILTIN.items()]
        + [_out(p.id, PlaybookIn(name=p.name, description=p.description, steps=p.steps), False) for p in own]
    )


async def get_playbook(session: AsyncSession, ws: str, playbook_id: str) -> PlaybookOut:
    if playbook_id in BUILTIN:
        return _out(playbook_id, BUILTIN[playbook_id], True)
    row = await session.get(Playbook, (ws, playbook_id))
    if row is None:
        raise NotFound(f"Playbook '{playbook_id}' not found.")
    return _out(row.id, PlaybookIn(name=row.name, description=row.description, steps=row.steps), False)


async def save_playbook(
    session: AsyncSession, ws: str, body: PlaybookIn, playbook_id: str | None = None
) -> PlaybookOut:
    body = _clean(body)
    if playbook_id in BUILTIN:
        raise Invalid("Built-in playbooks can't be changed. Save a copy under a new name instead.")
    steps = [s.model_dump() for s in body.steps]
    if playbook_id:
        row = await session.get(Playbook, (ws, playbook_id))
        if row is None:
            raise NotFound(f"Playbook '{playbook_id}' not found.")
        row.name, row.description, row.steps, row.updated_at = body.name, body.description, steps, utcnow()
    else:
        base = slugify(body.name) or "playbook"
        pid, n = base, 2
        while pid in BUILTIN or await session.get(Playbook, (ws, pid)):
            pid, n = f"{base}-{n}", n + 1
        row = Playbook(workspace_id=ws, id=pid, name=body.name, description=body.description, steps=steps)
        session.add(row)
    await session.flush()
    emit(session, Event("playbook.updated", ws, {"playbook_id": row.id}))
    return _out(row.id, body, False)


async def delete_playbook(session: AsyncSession, ws: str, playbook_id: str) -> None:
    if playbook_id in BUILTIN:
        raise Invalid("Built-in playbooks can't be deleted.")
    row = await session.get(Playbook, (ws, playbook_id))
    if row is None:
        raise NotFound(f"Playbook '{playbook_id}' not found.")
    await session.delete(row)
    emit(session, Event("playbook.updated", ws, {"playbook_id": playbook_id}))


# ---- runs -----------------------------------------------------------------------------------------


def _fill(text: str, goal: str) -> str:
    return text.replace("{goal}", goal)


def _defuse(text: str) -> str:
    return text.replace("@", "@\u200b")  # a zero-width space: shown as @name, but not a mention


def _clip(text: str, n: int = OUTPUT_CHARS) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


async def _start_step(session: AsyncSession, run: PlaybookRun, step: dict[str, Any], done: dict[str, Task]) -> int:
    """Create the step's task, with the run's notes and the outputs of the steps it waited on."""
    agent = OWNER_ID if step["role"] == OWNER_ID else run.roles[step["role"]]
    number = next(i for i, s in enumerate(run.steps, 1) if s["key"] == step["key"])
    parts = [_fill(step.get("description") or "", run.goal)]
    parts.append(f"Step {number} of {len(run.steps)} in the **{run.name}** playbook for: {run.goal}")
    if run.notes and not step["after"]:
        parts.append(f"**Notes:**\n{run.notes}")
    # Agents are named without @, and @handles in outputs are defused, so the new task's announcement
    # wakes only the agent it's for.
    inputs = [
        f"- **{t.title}** (#{t.id}, by {t.owner_id or 'nobody'}): {_defuse(_clip(t.output or '(no output)'))}"
        for t in (done[k] for k in step["after"] if k in done)
    ]
    if inputs:
        parts.append("**From the steps before this one:**\n" + "\n".join(inputs))
    task = await tasks_svc.create_task(
        session,
        _owner(run.workspace_id),
        _fill(step["title"], run.goal),
        owner=agent,
        required_output=step.get("required_output") or "",
        description="\n\n".join(p for p in parts if p),
        thread_id=run.thread_id,
    )
    return task.id


def _owner(ws: str) -> Actor:
    return Actor(workspace_id=ws, id=OWNER_ID, name="Owner", kind="human", is_admin=True)


async def start_run(session: AsyncSession, actor: Actor, playbook_id: str, body: RunIn) -> PlaybookRunOut:
    ws = actor.workspace_id
    pb = await get_playbook(session, ws, playbook_id)
    goal = " ".join(body.goal.split())
    if not goal:
        raise Invalid("Say what this run is for.")
    roles: dict[str, str] = {}
    for role in pb.roles:
        agent_id = (body.roles.get(role) or "").strip().lstrip("@")
        if not agent_id:
            raise Invalid(f"Pick who plays '{role}'.")
        agent = await agents_svc.get_agent(session, ws, agent_id)
        if agent.kind == "integration" or not agent.is_active:
            raise Invalid(f"@{agent.id} can't take tasks right now (an integration, or paused).")
        roles[role] = agent.id
    if body.thread_id is not None:
        thread = await threads_svc.get_thread(session, ws, body.thread_id)
    else:
        thread = await threads_svc.create_thread(session, _owner(ws), f"{pb.name}: {goal}"[:200])

    steps = [s.model_dump() for s in pb.steps]
    run = PlaybookRun(
        workspace_id=ws,
        playbook_id=pb.id,
        name=pb.name,
        goal=goal,
        notes=body.notes.strip(),
        thread_id=thread.id,
        roles=roles,
        steps=steps,
        created_by=actor.id,
    )
    session.add(run)
    await session.flush()
    # The plan, without @mentions: each agent is pulled in by its own task when its step starts.
    label = {s["key"]: s["title"].split(":")[0].replace("{goal}", "").strip() or s["key"] for s in steps}
    plan = []
    for i, s in enumerate(steps, 1):
        who = "you" if s["role"] == OWNER_ID else f"**{roles[s['role']]}**"
        after = f", after {', '.join(label[a] for a in s['after'])}" if s["after"] else ""
        plan.append(f"{i}. {label[s['key']]}: {who}{after}")
    intro = f"Running the **{pb.name}** playbook for: {goal}\n\n" + "\n".join(plan)
    if run.notes:
        intro += f"\n\n**Notes:**\n{run.notes}"
    await threads_svc.post_message(session, _owner(ws), intro, thread_id=thread.id, kind="system")
    for s in steps:
        task_id = await _start_step(session, run, s, {}) if not s["after"] else None
        session.add(PlaybookStep(run_id=run.id, key=s["key"], workspace_id=ws, task_id=task_id))
    await session.flush()
    emit(session, Event("playbook.run", ws, {"run_id": run.id, "status": run.status}))
    return (await _run_outs(session, [run]))[0]


async def advance(session: AsyncSession, task: Task) -> None:
    """A task just closed: if it's a playbook step, start whatever was waiting on it."""
    step = await session.scalar(select(PlaybookStep).where(PlaybookStep.task_id == task.id))
    if step is None:
        return
    run = await session.scalar(select(PlaybookRun).where(PlaybookRun.id == step.run_id).with_for_update())
    if run is None or run.status != "running":
        return
    rows = {s.key: s for s in await session.scalars(select(PlaybookStep).where(PlaybookStep.run_id == run.id))}
    ids = [r.task_id for r in rows.values() if r.task_id]
    tasks = {t.id: t for t in await session.scalars(select(Task).where(Task.id.in_(ids)))} if ids else {}
    done = {k: tasks[r.task_id] for k, r in rows.items() if r.task_id in tasks and tasks[r.task_id].status == "done"}
    for s in run.steps:
        row = rows.get(s["key"])
        if row is not None and row.task_id is None and all(a in done for a in s["after"]):
            row.task_id = await _start_step(session, run, s, done)
    if len(done) == len(run.steps):
        run.status, run.finished_at = "done", utcnow()
    await session.flush()
    emit(session, Event("playbook.run", run.workspace_id, {"run_id": run.id, "status": run.status}))


async def cancel_run(session: AsyncSession, ws: str, run_id: int) -> PlaybookRunOut:
    run = await session.get(PlaybookRun, run_id)
    if run is None or run.workspace_id != ws:
        raise NotFound(f"Playbook run {run_id} not found.")
    if run.status != "running":
        raise Conflict(f"Run {run_id} is already {run.status}.")
    run.status, run.finished_at = "cancelled", utcnow()
    rows = list(await session.scalars(select(PlaybookStep).where(PlaybookStep.run_id == run.id)))
    for r in rows:
        if r.task_id:
            t = await session.get(Task, r.task_id)
            if t is not None and t.status not in CLOSED_STATUSES:
                await tasks_svc.update_task(
                    session, _owner(ws), t.id, status="cancelled", note="Playbook run cancelled."
                )
    await session.flush()
    emit(session, Event("playbook.run", ws, {"run_id": run.id, "status": run.status}))
    return (await _run_outs(session, [run]))[0]


async def _run_outs(session: AsyncSession, runs: list[PlaybookRun]) -> list[PlaybookRunOut]:
    run_ids = [r.id for r in runs]
    steps: dict[int, dict[str, int | None]] = {}
    for s in await session.scalars(select(PlaybookStep).where(PlaybookStep.run_id.in_(run_ids))):
        steps.setdefault(s.run_id, {})[s.key] = s.task_id
    ids = [t for m in steps.values() for t in m.values() if t]
    status = dict((await session.execute(select(Task.id, Task.status).where(Task.id.in_(ids)))).all()) if ids else {}
    out = []
    for r in runs:
        m = steps.get(r.id, {})
        out.append(
            PlaybookRunOut(
                id=r.id,
                playbook_id=r.playbook_id,
                name=r.name,
                goal=r.goal,
                thread_id=r.thread_id,
                status=r.status,  # type: ignore[arg-type]
                roles=r.roles,
                steps=[
                    RunStepOut(
                        key=s["key"],
                        title=_fill(s["title"], r.goal),
                        role=s["role"],
                        agent=OWNER_ID if s["role"] == OWNER_ID else r.roles.get(s["role"], ""),
                        after=s["after"],
                        task_id=m.get(s["key"]),
                        status=status.get(m.get(s["key"]), "waiting") if m.get(s["key"]) else "waiting",
                    )
                    for s in r.steps
                ],
                created_at=r.created_at,
                finished_at=r.finished_at,
            )
        )
    return out


async def list_runs(session: AsyncSession, ws: str, status: str = "", limit: int = 50) -> PlaybookRunList:
    q = select(PlaybookRun).where(PlaybookRun.workspace_id == ws)
    wanted = [s.strip() for s in status.split(",") if s.strip()]
    if wanted:
        q = q.where(PlaybookRun.status.in_(wanted))
    runs = list(await session.scalars(q.order_by(PlaybookRun.id.desc()).limit(max(1, min(limit, 200)))))
    return PlaybookRunList(runs=await _run_outs(session, runs))
