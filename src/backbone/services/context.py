"""Shared context: durable facts, decisions and specs, addressable by key and scope."""

from __future__ import annotations

import re
from collections.abc import Sequence

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone.db.models import Agent, ContextEntry, Task, utcnow
from backbone.schemas import Actor, ContextList, ContextOut, ContextResult
from backbone.services import threads as threads_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.common import MAX_BODY, clamp, context_out
from backbone.services.errors import Conflict, Invalid, NotFound
from backbone.services.events import Event, emit

SCOPE_RE = re.compile(r"^(global|thread:\d+|task:\d+|agent:[a-z0-9][a-z0-9_-]{1,63})$")
KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}$")
PREVIEW_CHARS = 600


async def _validate_scope(session: AsyncSession, ws: str, scope: str) -> tuple[str, int | None]:
    """Returns the normalized scope and, for thread/task scopes, the thread to announce in."""
    scope = (scope or "global").strip().lower()
    if not SCOPE_RE.match(scope):
        raise Invalid("scope must be 'global', 'thread:<id>', 'task:<id>' or 'agent:<id>'.")
    kind, _, ref = scope.partition(":")
    if kind == "thread":
        return scope, (await threads_svc.get_thread(session, ws, int(ref))).id
    if kind == "task":
        task = await session.get(Task, int(ref))
        if task is None or task.workspace_id != ws:
            raise NotFound(f"Task {ref} not found.")
        return scope, task.thread_id
    if kind == "agent" and await session.get(Agent, (ws, ref)) is None:
        raise NotFound(f"No agent '{ref}'.")
    return scope, None


def _clean_tags(tags: Sequence[str] | None) -> list[str]:
    seen: list[str] = []
    for t in tags or []:
        t = t.strip().lower().lstrip("#")[:40]
        if t and t not in seen:
            seen.append(t)
    return seen[:20]


async def share_context(
    session: AsyncSession,
    actor: Actor,
    content: str,
    *,
    key: str | None = None,
    title: str | None = None,
    scope: str = "global",
    tags: Sequence[str] | None = None,
    expected_version: int | None = None,
) -> ContextResult:
    content = (content or "").strip()
    if not content:
        raise Invalid("content is empty.")
    if len(content) > MAX_BODY:
        raise Invalid(f"content is {len(content)} chars; the limit is {MAX_BODY}.")
    key = (key or "").strip() or None
    if key and not KEY_RE.match(key):
        raise Invalid("key: up to 128 chars of letters, digits and _ . : / - (e.g. 'project/api-spec').")
    ws = actor.workspace_id
    scope, announce_thread = await _validate_scope(session, ws, scope)

    entry = None
    if key:
        entry = (
            await session.execute(
                select(ContextEntry)
                .where(
                    ContextEntry.workspace_id == ws,
                    ContextEntry.scope == scope,
                    ContextEntry.key == key,
                )
                .with_for_update()
            )
        ).scalar_one_or_none()
    created = entry is None
    if entry is None:
        entry = ContextEntry(
            workspace_id=ws,
            scope=scope,
            key=key,
            title=(title or key or content.splitlines()[0])[:200].strip(),
            content=content,
            tags=_clean_tags(tags),
            author_id=actor.id,
        )
        session.add(entry)
    else:
        if expected_version is not None and expected_version != entry.version:
            raise Conflict(
                f"Context '{key}' is at version {entry.version} (last written by {entry.author_id}), "
                f"not {expected_version}. Read it with get_context and merge."
            )
        entry.content = content
        if title is not None and title.strip():
            entry.title = title.strip()[:200]
        if tags is not None:
            entry.tags = _clean_tags(tags)
        entry.author_id = actor.id
        entry.version += 1
        entry.updated_at = utcnow()
    await session.flush()

    if announce_thread is not None:
        verb = "shared" if created else f"updated (v{entry.version})"
        label = f"`{key}`" if key else f"#{entry.id}"
        await threads_svc.post_message(
            session, actor, f"Context {label} {verb}: **{entry.title}**", thread_id=announce_thread, kind="context"
        )
    emit(session, Event("context.updated", ws, {"context_id": entry.id, "scope": scope, "key": key}))
    return ContextResult(entry=context_out(entry), created=created)


async def get_context(
    session: AsyncSession,
    ws: str,
    *,
    key: str | None = None,
    id: int | None = None,
    scope: str | None = None,
    query: str | None = None,
    tag: str | None = None,
    limit: int | None = 20,
) -> ContextList:
    # Bridged modes contribute their global entries, read-only and marked with from_mode.
    sources = await workspaces_svc.sources_for(session, ws)
    mode_names = await workspaces_svc.names(session) if sources else {}

    def out(entry: ContextEntry, max_chars: int | None = None) -> ContextOut:
        o = context_out(entry, max_chars)
        if entry.workspace_id != ws:
            o.from_mode = mode_names.get(entry.workspace_id, entry.workspace_id)
        return o

    def visible_entry(entry: ContextEntry | None) -> bool:
        if entry is None:
            return False
        return entry.workspace_id == ws or (entry.workspace_id in sources and entry.scope == "global")

    if id is not None:
        entry = await session.get(ContextEntry, id)
        if not visible_entry(entry):
            raise NotFound(f"Context entry {id} not found.")
        return ContextList(entries=[out(entry)])  # type: ignore[arg-type]

    visible = ContextEntry.workspace_id == ws
    if sources:
        visible = or_(visible, and_(ContextEntry.workspace_id.in_(sources), ContextEntry.scope == "global"))
    q = select(ContextEntry).where(visible).order_by(ContextEntry.updated_at.desc())
    if scope:
        q = q.where(ContextEntry.scope == scope.strip().lower())
    if key:
        q = q.where(ContextEntry.key == key.strip())
        rows = list((await session.execute(q.limit(10))).scalars())
        if not rows:
            raise NotFound(
                f"No context with key '{key}'"
                + (f" in scope '{scope}'" if scope else "")
                + ". Search with get_context(query=...)."
            )
        return ContextList(entries=[out(r) for r in rows])

    if query:
        like = query.strip().lower()
        q = q.where(
            or_(
                func.lower(ContextEntry.title).contains(like, autoescape=True),
                func.lower(ContextEntry.content).contains(like, autoescape=True),
                func.lower(func.coalesce(ContextEntry.key, "")).contains(like, autoescape=True),
            )
        )
    rows = list((await session.execute(q.limit(clamp(limit, 20) * (3 if tag else 1)))).scalars())
    if tag:
        wanted = tag.strip().lower().lstrip("#")
        rows = [r for r in rows if wanted in (r.tags or [])][: clamp(limit, 20)]
    entries = [out(r, PREVIEW_CHARS) for r in rows]
    hint = (
        "Long entries are cut to a preview (truncated=true); fetch one in full with get_context(id=...)."
        if any(e.truncated for e in entries)
        else ""
    )
    if not entries:
        hint = "No matching context."
    return ContextList(entries=entries, hint=hint)


async def delete_context(session: AsyncSession, actor: Actor, entry_id: int) -> ContextOut:
    entry = await session.get(ContextEntry, entry_id)
    if entry is None or entry.workspace_id != actor.workspace_id:
        raise NotFound(f"Context entry {entry_id} not found.")
    out = context_out(entry)
    await session.delete(entry)
    emit(
        session, Event("context.updated", actor.workspace_id, {"context_id": entry_id, "deleted": True, "by": actor.id})
    )
    return out
