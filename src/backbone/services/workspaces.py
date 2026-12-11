"""Modes (workspaces) and the one-way bridges between them.

Each mode is air-gapped: its own agents, threads, tasks and context. A bridge lets one mode's
agents read another mode's global context (notes and standing orders), read-only. Nothing else
ever crosses: no threads, no tasks, no agents, no scoped context.

Every mode has an owner: the server owner (owner_user_id None) or an account. Functions here take
`owner` and only ever see that owner's modes; bridges never cross owners. EVERYONE is for the CLI,
which runs as the server's operator.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from sqlalchemy import delete, func, select, true
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from backbone.db.models import User, Workspace, WorkspaceLink, utcnow
from backbone.schemas import WorkspaceOut
from backbone.services.accounts import new_mode_id
from backbone.services.agents import WORKSPACE_ID_RE, ensure_workspace
from backbone.services.errors import Conflict, Invalid, NotFound

KINDS = {"personal", "work"}
MAX_WORKSPACES = 12
EVERYONE = "*"  # not a possible account id (those are hex)


def _owned(owner: str | None) -> ColumnElement[bool]:
    if owner == EVERYONE:
        return true()
    return Workspace.owner_user_id.is_(None) if owner is None else Workspace.owner_user_id == owner


async def sources_for(session: AsyncSession, ws: str) -> list[str]:
    """The modes whose global context `ws` may read."""
    q = select(WorkspaceLink.source_id).where(WorkspaceLink.workspace_id == ws)
    return list((await session.execute(q)).scalars())


async def names(session: AsyncSession) -> dict[str, str]:
    return dict((await session.execute(select(Workspace.id, Workspace.name))).all())


async def paused_ids(session: AsyncSession) -> set[str]:
    """Paused modes, and every mode of a disabled account."""
    paused = select(Workspace.id).where(Workspace.paused_at.is_not(None))
    disabled = select(Workspace.id).join(User, User.id == Workspace.owner_user_id).where(User.disabled_at.is_not(None))
    return set((await session.execute(paused.union(disabled))).scalars())


async def owners(session: AsyncSession) -> list[tuple[str, str | None]]:
    """(mode, owner account or None) for every mode, oldest first."""
    q = select(Workspace.id, Workspace.owner_user_id).order_by(Workspace.created_at, Workspace.id)
    return [(ws, owner) for ws, owner in (await session.execute(q)).all()]


def _out(w: Workspace, reads_from: Sequence[str]) -> WorkspaceOut:
    return WorkspaceOut(
        id=w.id, name=w.name, kind=w.kind, reads_from=sorted(reads_from), paused=w.paused_at is not None
    )


async def list_workspaces(session: AsyncSession, owner: str | None = None) -> list[WorkspaceOut]:
    q = select(Workspace).where(_owned(owner)).order_by(Workspace.created_at, Workspace.id)
    rows = (await session.execute(q)).scalars().all()
    ids = [w.id for w in rows]
    links = (await session.execute(select(WorkspaceLink).where(WorkspaceLink.workspace_id.in_(ids)))).scalars().all()
    reads: dict[str, list[str]] = {}
    for link in links:
        reads.setdefault(link.workspace_id, []).append(link.source_id)
    return [_out(w, reads.get(w.id, [])) for w in rows]


async def get_row(session: AsyncSession, ws_id: str) -> Workspace:
    ws = await session.get(Workspace, ws_id)
    if ws is None:
        raise NotFound(f"No mode '{ws_id}'.")
    return ws


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:64]


async def create_workspace(
    session: AsyncSession,
    name: str,
    kind: str = "work",
    ws_id: str | None = None,
    *,
    owner: str | None = None,
    limit: int = MAX_WORKSPACES,
) -> WorkspaceOut:
    """A new mode for `owner`. An account's mode gets a generated id: ids are shared by every account."""
    name = " ".join((name or "").split())[:128]
    if not name:
        raise Invalid("Give the mode a name, like Work.")
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {sorted(KINDS)}.")
    count = await session.scalar(select(func.count()).select_from(Workspace).where(_owned(owner)))
    if (count or 0) >= limit:
        raise Invalid(f"That's {limit} modes already, the most {'an account' if owner else 'this server'} can have.")
    if owner is not None:
        ws_id = await new_mode_id(session, _slug(name))
    ws_id = (ws_id or _slug(name)).strip().lower()
    if not WORKSPACE_ID_RE.match(ws_id):
        raise Invalid("Mode id must be 2-64 chars: lowercase letters, digits, '-' or '_'.")
    if await session.get(Workspace, ws_id):
        raise Conflict(f"There is already a mode called '{ws_id}'.")
    ws = await ensure_workspace(session, ws_id, name)
    ws.kind = kind
    ws.owner_user_id = owner
    await session.flush()
    return _out(ws, [])


async def update_workspace(
    session: AsyncSession,
    ws_id: str,
    *,
    name: str | None = None,
    kind: str | None = None,
    reads_from: Sequence[str] | None = None,
    paused: bool | None = None,
    owner: str | None = None,
) -> WorkspaceOut:
    ws = await session.get(Workspace, ws_id)
    if ws is None or (owner != EVERYONE and ws.owner_user_id != owner):
        raise NotFound(f"No mode '{ws_id}'.")
    if name is not None:
        ws.name = " ".join(name.split())[:128] or ws.name
    if kind is not None:
        if kind not in KINDS:
            raise Invalid(f"kind must be one of {sorted(KINDS)}.")
        ws.kind = kind
    if paused is not None:
        ws.paused_at = (ws.paused_at or utcnow()) if paused else None
    if reads_from is not None:
        wanted = sorted(set(reads_from))
        # Only the same owner's modes, whoever asks: a bridge to someone else's mode would read their notes.
        known = {w.id for w in await list_workspaces(session, ws.owner_user_id)}
        for src in wanted:
            if src == ws_id:
                raise Invalid("A mode can't bridge to itself.")
            if src not in known:
                raise NotFound(f"No mode '{src}'.")
        await session.execute(delete(WorkspaceLink).where(WorkspaceLink.workspace_id == ws_id))
        session.add_all(WorkspaceLink(workspace_id=ws_id, source_id=src) for src in wanted)
    await session.flush()
    return _out(ws, await sources_for(session, ws_id))


async def pause_all(session: AsyncSession, paused: bool, owner: str | None = None) -> list[WorkspaceOut]:
    """The big switch: pause (or resume) every mode the owner has at once."""
    for ws in (await session.execute(select(Workspace).where(_owned(owner)))).scalars():
        ws.paused_at = (ws.paused_at or utcnow()) if paused else None
    await session.flush()
    return await list_workspaces(session, owner)
