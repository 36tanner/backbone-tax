"""Take your knowledge with you.

Export a mode as one file (notes, standing orders, playbooks, finished work, and optionally every thread)
and import it into any Backbone mode: a new account, another server, or the same one after a fresh start.
Imports also read ChatGPT and Claude data exports, so switching AI accounts doesn't mean starting over.

Everything imported becomes notes your agents can search (get_context), tagged with where it came from.
No AI calls: nothing is summarised, so it costs nothing and nothing is lost. Re-importing the same file
adds nothing twice: each note's key is derived from its source.

Never exported: tokens, passwords, provider keys, connection secrets.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backbone import __version__
from backbone.db.models import Agent, ContextEntry, Message, Playbook, Task, Thread, Workspace, utcnow
from backbone.schemas import OWNER_ID, PlaybookIn
from backbone.services import playbooks as playbooks_svc
from backbone.services import profiles as profiles_svc
from backbone.services.common import MAX_BODY
from backbone.services.errors import Invalid, NotFound
from backbone.services.events import Event, emit

FORMAT = "backbone-knowledge"
VERSION = 1
MAX_NOTES = 20_000
NOTE_CHARS = MAX_BODY - 2_000
EXPORT_TASKS = 2_000
EXPORT_THREADS = 500
EXPORT_MESSAGES = 400  # per thread, newest kept


def _iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def _key(source: str, *parts: Any) -> str:
    digest = hashlib.sha256("\x00".join(str(p) for p in parts).encode()).hexdigest()[:20]
    return f"import/{source}/{digest}"


def _clip(text: str, n: int = NOTE_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= n else text[: n - 40].rstrip() + "\n\n… (cut here: the rest was too long)"


# ---- export ------------------------------------------------------------------------------------------


async def export_mode(session: AsyncSession, ws: str, *, threads: bool = False) -> dict[str, Any]:
    mode = await session.get(Workspace, ws)
    if mode is None:
        raise NotFound(f"Mode '{ws}' not found.")
    notes = [
        {
            "key": e.key,
            "title": e.title,
            "content": e.content,
            "tags": e.tags or [],
            "author": e.author_id,
            "updated_at": _iso(e.updated_at),
        }
        for e in await session.scalars(
            select(ContextEntry)
            .where(ContextEntry.workspace_id == ws, ContextEntry.scope == "global")
            .order_by(ContextEntry.id)
        )
    ]
    playbooks = [
        {"name": p.name, "description": p.description, "steps": p.steps}
        for p in await session.scalars(select(Playbook).where(Playbook.workspace_id == ws).order_by(Playbook.id))
    ]
    crew = [
        {"id": a.id, "name": a.name, "kind": a.kind}
        for a in await session.scalars(select(Agent).where(Agent.workspace_id == ws, Agent.id != OWNER_ID))
        if a.kind in ("agent", "human")
    ]
    tasks = [
        {
            "title": t.title,
            "status": t.status,
            "owner": t.owner_id,
            "created_by": t.created_by,
            "description": t.description,
            "required_output": t.required_output,
            "output": t.output,
            "created_at": _iso(t.created_at),
            "completed_at": _iso(t.completed_at),
        }
        for t in await session.scalars(
            select(Task).where(Task.workspace_id == ws).order_by(Task.updated_at.desc()).limit(EXPORT_TASKS)
        )
    ]
    out: dict[str, Any] = {
        "name": mode.name,
        "kind": mode.kind,
        "settings": {k: v for k, v in profiles_svc.settings_of(mode).items() if k in ("profile", "autonomy")},
        "notes": notes,
        "playbooks": playbooks,
        "crew": crew,
        "tasks": tasks,
    }
    if threads:
        rows = list(
            await session.scalars(
                select(Thread).where(Thread.workspace_id == ws).order_by(Thread.id.desc()).limit(EXPORT_THREADS)
            )
        )
        out["threads"] = []
        for t in rows:
            msgs = list(
                await session.scalars(
                    select(Message).where(Message.thread_id == t.id).order_by(Message.id.desc()).limit(EXPORT_MESSAGES)
                )
            )
            out["threads"].append(
                {
                    "title": t.title,
                    "created_at": _iso(t.created_at),
                    "messages": [
                        {"author": m.author_id, "kind": m.kind, "body": m.body, "created_at": _iso(m.created_at)}
                        for m in reversed(msgs)
                    ],
                }
            )
    return out


async def export_pack(session: AsyncSession, mode_ids: list[str], *, threads: bool = False) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "version": VERSION,
        "exported_at": utcnow().isoformat(),
        "app": f"Backbone {__version__}",
        "note": "Notes, standing orders, playbooks and work history. No passwords, tokens or keys.",
        "modes": [await export_mode(session, ws, threads=threads) for ws in mode_ids],
    }


async def brief(session: AsyncSession, ws: str) -> str:
    """A plain-text briefing to paste into any AI's memory or project instructions."""
    m = await export_mode(session, ws)
    orders = [n for n in m["notes"] if "decision" in n["tags"]]
    notes = [n for n in m["notes"] if "decision" not in n["tags"] and not (n["key"] or "").startswith("import/")]
    done = [t for t in m["tasks"] if t["status"] == "done"][:25]
    open_ = [t for t in m["tasks"] if t["status"] in ("todo", "in_progress", "review", "blocked")][:25]
    lines = [f"# About me and my work ({m['name']})", ""]
    profile = profiles_svc.PROFILES.get(m["settings"].get("profile") or "")
    if profile:
        lines += [f"I'm set up as: {profile.label} ({profile.blurb})", ""]
    if orders:
        lines += [
            "## How I want things done",
            *(f"- **{n['title'] or 'Rule'}**: {_one(n['content'])}" for n in orders),
            "",
        ]
    if notes:
        lines += [
            "## Things to know",
            *(f"- **{n['title'] or n['key'] or 'Note'}**: {_one(n['content'])}" for n in notes[:40]),
            "",
        ]
    if open_:
        lines += ["## What's in progress", *(f"- {t['title']} ({t['status'].replace('_', ' ')})" for t in open_), ""]
    if done:
        lines += [
            "## Recently finished",
            *(f"- {t['title']}" + (f": {_one(t['output'], 160)}" if t["output"] else "") for t in done),
            "",
        ]
    lines.append(f"_Exported from Backbone on {datetime.now(UTC).date().isoformat()}._")
    return "\n".join(lines)


def _one(text: str | None, n: int = 240) -> str:
    flat = " ".join((text or "").split())
    return flat if len(flat) <= n else flat[: n - 1].rstrip() + "…"


# ---- reading an upload -----------------------------------------------------------------------------


@dataclass
class Parsed:
    source: str  # backbone | chatgpt | claude
    notes: list[dict[str, Any]] = field(default_factory=list)  # key, title, content, tags
    playbooks: list[dict[str, Any]] = field(default_factory=list)
    crew: list[dict[str, Any]] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    modes: list[str] = field(default_factory=list)
    skipped: int = 0


def parse_upload(path: Path, mode_index: int = 0) -> Parsed:
    """Read a Backbone pack, a ChatGPT export or a Claude export (zip or JSON). Runs in a worker thread."""
    raw_files: dict[str, bytes] = {}
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                name = info.filename.rsplit("/", 1)[-1]
                if name in ("conversations.json", "projects.json", "memories.json") or (
                    name.endswith(".json") and "backbone" in name.lower()
                ):
                    if info.file_size > 500 * 1024 * 1024:
                        raise Invalid(f"{name} is over 500 MB.")
                    raw_files[name] = z.read(info)
        if not raw_files:
            raise Invalid("That zip has no conversations.json or Backbone export in it.")
    else:
        raw_files["upload.json"] = path.read_bytes()

    docs: dict[str, Any] = {}
    for name, raw in raw_files.items():
        try:
            docs[name] = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as e:
            raise Invalid(f"{name} isn't valid JSON.") from e

    for doc in docs.values():
        if isinstance(doc, dict) and doc.get("format") == FORMAT:
            return _from_pack(doc, mode_index)
    conversations = docs.get("conversations.json", docs.get("upload.json"))
    if isinstance(conversations, list) and conversations and isinstance(conversations[0], dict):
        first = conversations[0]
        if "mapping" in first:
            return _from_chatgpt(conversations)
        if "chat_messages" in first:
            parsed = _from_claude(conversations)
            _claude_projects(parsed, docs.get("projects.json"))
            return parsed
    raise Invalid("Couldn't tell what this is. Upload a Backbone export, or a ChatGPT or Claude data export.")


def _from_pack(doc: dict[str, Any], mode_index: int) -> Parsed:
    if int(doc.get("version") or 0) > VERSION:
        raise Invalid("This export is from a newer Backbone. Update this server first.")
    modes = doc.get("modes") or []
    if not modes:
        raise Invalid("The export has no modes in it.")
    if not 0 <= mode_index < len(modes):
        raise Invalid(f"Pick a mode from 0 to {len(modes) - 1}.")
    m = modes[mode_index]
    p = Parsed("backbone", modes=[str(x.get("name") or f"Mode {i + 1}") for i, x in enumerate(modes)])
    origin = m.get("name") or "export"
    for n in m.get("notes") or []:
        content = str(n.get("content") or "").strip()
        if not content:
            continue
        key = n.get("key") or _key("backbone", origin, n.get("title"), content)
        p.notes.append(
            {
                "key": str(key)[:128],
                "title": str(n.get("title") or "")[:200],
                "content": _clip(content),
                "tags": [str(t)[:40] for t in (n.get("tags") or [])][:20],
            }
        )
    for t in m.get("tasks") or []:
        if t.get("status") != "done" or not (t.get("output") or t.get("description")):
            continue
        body = "\n\n".join(
            x
            for x in (
                str(t.get("description") or "").strip(),
                f"**Result**\n{t['output'].strip()}" if t.get("output") else "",
                f"_Done by @{t.get('owner')}, {str(t.get('completed_at') or '')[:10]}_" if t.get("owner") else "",
            )
            if x
        )
        p.notes.append(
            {
                "key": _key("backbone", origin, "task", t.get("title"), t.get("created_at")),
                "title": f"Done: {t.get('title') or ''!s}"[:200],
                "content": _clip(body),
                "tags": ["imported", "work-history"],
            }
        )
    for th in m.get("threads") or []:
        lines = [f"**{x.get('author')}**: {str(x.get('body') or '').strip()}" for x in th.get("messages") or []]
        if not lines:
            continue
        p.notes.append(
            {
                "key": _key("backbone", origin, "thread", th.get("title"), th.get("created_at")),
                "title": f"Thread: {th.get('title') or ''!s}"[:200],
                "content": _clip("\n\n".join(lines)),
                "tags": ["imported", "conversation"],
            }
        )
    for pb in m.get("playbooks") or []:
        try:
            p.playbooks.append(PlaybookIn.model_validate(pb).model_dump())
        except ValidationError:
            p.skipped += 1
    p.crew = [{"id": c.get("id"), "name": c.get("name")} for c in m.get("crew") or [] if c.get("id")]
    p.settings = {k: v for k, v in (m.get("settings") or {}).items() if k in ("profile", "autonomy")}
    return p


def _chatgpt_text(message: dict[str, Any]) -> str:
    content = message.get("content") or {}
    parts = content.get("parts") or ([content["text"]] if isinstance(content.get("text"), str) else [])
    return "\n".join(x for x in parts if isinstance(x, str)).strip()


def _from_chatgpt(conversations: list[dict[str, Any]]) -> Parsed:
    p = Parsed("chatgpt")
    for conv in conversations[:MAX_NOTES]:
        mapping = conv.get("mapping") or {}
        node_id = conv.get("current_node")
        chain = []
        seen: set[str] = set()
        while node_id and node_id in mapping and node_id not in seen:  # the branch you ended on
            seen.add(node_id)
            node = mapping[node_id]
            chain.append(node)
            node_id = node.get("parent")
        if not chain:  # no current_node: take every message in time order
            chain = sorted(mapping.values(), key=lambda n: (n.get("message") or {}).get("create_time") or 0)
        else:
            chain.reverse()
        lines = []
        for node in chain:
            msg = node.get("message") or {}
            role = (msg.get("author") or {}).get("role")
            text = _chatgpt_text(msg)
            if role in ("user", "assistant") and text:
                lines.append(f"**{'Me' if role == 'user' else 'ChatGPT'}**: {text}")
        if not lines:
            p.skipped += 1
            continue
        when = _date(conv.get("create_time"))
        title = str(conv.get("title") or "Untitled chat")
        p.notes.append(
            {
                "key": _key("chatgpt", conv.get("conversation_id") or conv.get("id") or title, conv.get("create_time")),
                "title": f"ChatGPT: {title}"[:200],
                "content": _clip(f"_{when}_\n\n" + "\n\n".join(lines)),
                "tags": ["imported", "chatgpt", "conversation"],
            }
        )
    return p


def _from_claude(conversations: list[dict[str, Any]]) -> Parsed:
    p = Parsed("claude")
    for conv in conversations[:MAX_NOTES]:
        lines = []
        for msg in conv.get("chat_messages") or []:
            text = (
                str(msg.get("text") or "").strip()
                or "\n".join(
                    str(c.get("text") or "") for c in msg.get("content") or [] if c.get("type") == "text"
                ).strip()
            )
            if text:
                lines.append(f"**{'Me' if msg.get('sender') == 'human' else 'Claude'}**: {text}")
        if not lines:
            p.skipped += 1
            continue
        title = str(conv.get("name") or "Untitled chat")
        p.notes.append(
            {
                "key": _key("claude", conv.get("uuid") or title, conv.get("created_at")),
                "title": f"Claude: {title}"[:200],
                "content": _clip(f"_{str(conv.get('created_at') or '')[:10]}_\n\n" + "\n\n".join(lines)),
                "tags": ["imported", "claude", "conversation"],
            }
        )
    return p


def _claude_projects(p: Parsed, projects: Any) -> None:
    if not isinstance(projects, list):
        return
    for proj in projects:
        name = str(proj.get("name") or "Project")
        parts = [str(proj.get("description") or "").strip(), str(proj.get("prompt_template") or "").strip()]
        for doc in proj.get("docs") or []:
            parts.append(f"### {doc.get('filename') or 'Document'}\n{str(doc.get('content') or '').strip()}")
        body = "\n\n".join(x for x in parts if x)
        if body:
            p.notes.append(
                {
                    "key": _key("claude", "project", proj.get("uuid") or name),
                    "title": f"Claude project: {name}"[:200],
                    "content": _clip(body),
                    "tags": ["imported", "claude", "project"],
                }
            )


def _date(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts), UTC).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


# ---- writing it ------------------------------------------------------------------------------------


async def import_parsed(session: AsyncSession, ws: str, p: Parsed) -> dict[str, Any]:
    mode = await session.get(Workspace, ws)
    if mode is None:
        raise NotFound(f"Mode '{ws}' not found.")
    existing = set(
        await session.scalars(
            select(ContextEntry.key).where(
                ContextEntry.workspace_id == ws, ContextEntry.scope == "global", ContextEntry.key.is_not(None)
            )
        )
    )
    added = 0
    for n in p.notes[:MAX_NOTES]:
        if n["key"] in existing:
            continue
        existing.add(n["key"])
        tags = sorted(set(n["tags"]) | ({"imported"} if p.source != "backbone" else set()))
        session.add(
            ContextEntry(
                workspace_id=ws,
                scope="global",
                key=n["key"],
                title=n["title"],
                content=n["content"],
                tags=tags,
                author_id=OWNER_ID,
            )
        )
        added += 1
    have = {name for name in await session.scalars(select(Playbook.name).where(Playbook.workspace_id == ws))}
    playbooks = 0
    for pb in p.playbooks:
        if pb["name"] not in have and pb["name"] not in {b.name for b in playbooks_svc.BUILTIN.values()}:
            await playbooks_svc.save_playbook(session, ws, PlaybookIn.model_validate(pb))
            have.add(pb["name"])
            playbooks += 1
    settings = profiles_svc.settings_of(mode)
    if p.settings.get("profile") in profiles_svc.PROFILES and not settings.get("profile"):
        mode.settings = {**settings, "profile": p.settings["profile"]}
    await session.flush()
    present = set(await session.scalars(select(Agent.id).where(Agent.workspace_id == ws)))
    emit(session, Event("context.updated", ws, {"imported": added}))
    return {
        "source": p.source,
        "notes_added": added,
        "notes_already_here": len(p.notes) - added,
        "playbooks_added": playbooks,
        "skipped": p.skipped,
        "modes_in_file": p.modes,
        "crew_to_add": [c for c in p.crew if c["id"] not in present],
    }
