"""Command line: `backbone serve`, `backbone agent add claude-code`, `backbone backup`, ..."""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession

from backbone import __version__
from backbone.config import Settings, load_settings
from backbone.db.engine import Database
from backbone.db.models import User
from backbone.schemas import DEFAULT_WORKSPACE
from backbone.services import accounts as accounts_svc
from backbone.services import agents as agents_svc
from backbone.services import workspaces as workspaces_svc
from backbone.services.errors import HubError, NotFound


def _connect_help(settings: Settings, agent_id: str, token: str) -> str:
    url = f"{settings.base_url}/mcp"
    return f"""
Token for '{agent_id}' (shown once; store it now):

  {token}

Claude Code:
  claude mcp add --transport http --scope user backbone {url} \\
    --header "Authorization: Bearer {token}"

Any MCP client: Streamable HTTP at {url} with header  Authorization: Bearer <token>
"""


async def _with_db(settings: Settings, fn):  # type: ignore[no-untyped-def]
    db = Database(settings.resolved_database_url)
    try:
        if settings.auto_migrate:
            await db.migrate()
        async with db.session() as s:
            await agents_svc.ensure_workspace(s, DEFAULT_WORKSPACE, "Personal")
            return await fn(s)
    finally:
        await db.dispose()


def cmd_serve(args: argparse.Namespace, settings: Settings) -> None:
    import uvicorn

    from backbone.app import create_app

    host = args.host or settings.host
    port = args.port or settings.port
    settings = load_settings(host=host, port=port)
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        log_config=None,
        access_log=False,
        proxy_headers=True,
        forwarded_allow_ips=settings.forwarded_allow_ips,
        timeout_graceful_shutdown=10,
    )


def cmd_mode(args: argparse.Namespace, settings: Settings) -> None:
    if args.mode_cmd == "add":
        out = asyncio.run(_with_db(settings, lambda s: workspaces_svc.create_workspace(s, args.name, args.kind)))
        print(
            f"Created mode '{out.name}' (id {out.id}). Add agents to it with: backbone agent add <id> --mode {out.id}"
        )
        print("A running server picks it up within 15 seconds.")
    elif args.mode_cmd in ("pause", "resume"):
        paused = args.mode_cmd == "pause"
        if args.id == "all":  # the operator's big switch: every mode on the server, accounts' included
            asyncio.run(_with_db(settings, lambda s: workspaces_svc.pause_all(s, paused, workspaces_svc.EVERYONE)))
        else:
            ws = _mode_id(args.id)
            asyncio.run(
                _with_db(
                    settings,
                    lambda s: workspaces_svc.update_workspace(s, ws, paused=paused, owner=workspaces_svc.EVERYONE),
                )
            )
        print(f"{'Paused' if paused else 'Resumed'} {args.id}. A running server notices within 15 seconds.")
    else:
        for w in asyncio.run(_with_db(settings, workspaces_svc.list_workspaces)):
            reads = f"  reads: {', '.join(w.reads_from)}" if w.reads_from else ""
            shown = "personal" if w.id == DEFAULT_WORKSPACE else w.id
            paused = "  (paused)" if w.paused else ""
            print(f"{shown:<16} {w.name:<20} {w.kind}{reads}{paused}")


def _mode_id(mode: str) -> str:
    # "personal" is how people say the mode every install starts with.
    return DEFAULT_WORKSPACE if mode.strip().lower() == "personal" else mode.strip().lower()


def cmd_agent(args: argparse.Namespace, settings: Settings) -> None:
    args.mode = _mode_id(args.mode)
    known = asyncio.run(_with_db(settings, workspaces_svc.names))
    if args.mode not in known:
        sys.exit(f"error: no mode '{args.mode}'. Create it with: backbone mode add <name>")
    if args.agent_cmd == "add":
        created = asyncio.run(
            _with_db(
                settings,
                lambda s: agents_svc.create_agent(s, args.mode, args.id, args.name, args.kind, args.description or ""),
            )
        )
        print(_connect_help(settings, created.agent.id, created.token))
    elif args.agent_cmd == "token":
        created = asyncio.run(_with_db(settings, lambda s: agents_svc.rotate_token(s, args.mode, args.id)))
        print(_connect_help(settings, created.agent.id, created.token))
        print("The previous token stops working within 10 seconds.")
    elif args.agent_cmd in ("pause", "disable", "resume"):
        on = args.agent_cmd == "resume"
        asyncio.run(_with_db(settings, lambda s: agents_svc.update_agent(s, args.mode, args.id, is_active=on)))
        if on:
            print(f"Resumed {args.id}.")
        else:
            print(f"Paused {args.id}: it's refused until you run: backbone agent resume {args.id}")
            print("To cut it off for good instead, issue a new token: backbone agent token " + args.id)
    else:
        agents = asyncio.run(_with_db(settings, lambda s: agents_svc.list_agents(s, args.mode, include_inactive=True)))
        for a in agents:
            seen = a.last_seen_at.strftime("%Y-%m-%d %H:%M") if a.last_seen_at else "never"
            state = "" if a.is_active else "  (paused)"
            print(f"{a.id:<20} {a.kind:<6} open tasks: {a.open_tasks:<3} last seen: {seen}{state}")


def _new_password() -> str:
    return secrets.token_urlsafe(12)


def cmd_user(args: argparse.Namespace, settings: Settings) -> None:
    """Accounts on a hosted server. They sign in at the console with email and password."""

    async def find(s: AsyncSession) -> User:
        user = await accounts_svc.by_email(s, args.email)
        if user is None:
            raise NotFound(f"No account for {args.email}.")
        return user

    if args.user_cmd == "add":
        password = _new_password()

        async def add(s: AsyncSession) -> str:
            user = await accounts_svc.create_user(s, args.email, password, args.name or "")
            return (await accounts_svc.modes_of(s, user.id))[0]

        mode = asyncio.run(_with_db(settings, add))
        print(f"Created an account for {args.email} with the mode {mode}.")
        print(f"Temporary password (shown once): {password}")
        print(f"They sign in at {settings.base_url} and change it on the Account page.")
    elif args.user_cmd == "password":
        password = _new_password()

        async def reset(s: AsyncSession) -> None:
            await accounts_svc.set_password(s, await find(s), password)

        asyncio.run(_with_db(settings, reset))
        print(f"New password for {args.email} (shown once): {password}")
        print("Every console session of theirs is signed out.")
    elif args.user_cmd in ("disable", "enable"):
        disabled = args.user_cmd == "disable"

        async def toggle(s: AsyncSession) -> None:
            await accounts_svc.set_disabled(s, (await find(s)).id, disabled)

        asyncio.run(_with_db(settings, toggle))
        if disabled:
            print(f"Disabled {args.email}: they can't sign in, and their agents are refused. Undo with enable.")
        else:
            print(f"Enabled {args.email}.")
        print("A running server notices within 15 seconds.")
    elif args.user_cmd == "remove":
        if not args.yes:
            sys.exit(f"This deletes {args.email} and everything in their modes, for good. Add --yes to go ahead.")

        async def remove(s: AsyncSession) -> int:
            return await accounts_svc.delete_user(s, (await find(s)).id)

        n = asyncio.run(_with_db(settings, remove))
        print(f"Deleted {args.email} and {n} mode{'s' if n != 1 else ''}.")
    else:
        rows = asyncio.run(_with_db(settings, accounts_svc.list_users))
        if not rows:
            print("No accounts yet. Add one with: backbone user add <email>")
        for user, modes in rows:
            seen = user.last_sign_in_at.strftime("%Y-%m-%d") if user.last_sign_in_at else "never"
            state = "  (disabled)" if user.disabled_at else ""
            print(f"{user.email:<36} modes: {modes:<3} last sign-in: {seen}{state}")


def cmd_invite(args: argparse.Namespace, settings: Settings) -> None:
    code = asyncio.run(_with_db(settings, lambda s: accounts_svc.create_invite(s, args.email, args.days)))
    if settings.signups != "invite":
        print(f"Note: BACKBONE_SIGNUPS is '{settings.signups}'. Set it to 'invite' for codes to be asked for.")
    who = f" for {args.email}" if args.email else ""
    print(f"One-time invite{who}, good for {args.days} days (shown once):")
    print(f"  {settings.base_url}/#join/{code}")


def cmd_db(args: argparse.Namespace, settings: Settings) -> None:
    db = Database(settings.resolved_database_url)

    async def go() -> None:
        try:
            await db.migrate()
        finally:
            await db.dispose()

    asyncio.run(go())
    print("Database is at the latest schema.")


def cmd_backup(args: argparse.Namespace, settings: Settings) -> None:
    """Consistent online copy of the SQLite database (safe while the server runs)."""
    if not settings.is_sqlite:
        sys.exit("backup works for SQLite; for Postgres use pg_dump.")
    src = Path(settings.resolved_database_url.split(":///", 1)[1])
    if not src.exists():
        sys.exit(f"No database at {src}")
    dest = (
        Path(args.dest)
        if args.dest
        else settings.data_dir / "backups" / (f"backbone-{datetime.now(UTC):%Y%m%d-%H%M%S}.db")
    )
    dest.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(src) as source, sqlite3.connect(dest) as target:
        source.backup(target)
    print(f"Backed up to {dest} ({dest.stat().st_size // 1024} KiB)")


def cmd_admin_token(args: argparse.Namespace, settings: Settings) -> None:
    print(settings.effective_admin_token)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="backbone", description="Backbone: a hub for agents to work together.")
    p.add_argument("--version", action="version", version=f"backbone {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    serve = sub.add_parser("serve", help="Run the server (console, REST API and MCP endpoint).")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    serve.set_defaults(fn=cmd_serve)

    agent = sub.add_parser("agent", help="Manage agents and their tokens.")
    asub = agent.add_subparsers(dest="agent_cmd", required=True)
    in_mode = argparse.ArgumentParser(add_help=False)
    in_mode.add_argument(
        "--mode",
        default=DEFAULT_WORKSPACE,
        help="Which mode (workspace) the agent lives in, e.g. work. Default: personal.",
    )
    add = asub.add_parser("add", parents=[in_mode], help="Register an agent and print its token.")
    add.add_argument("id", help="Short id used in @mentions, e.g. claude-code, grok")
    add.add_argument("--name")
    add.add_argument("--kind", default="agent", choices=sorted(agents_svc.KINDS))
    add.add_argument("--description")
    tok = asub.add_parser("token", parents=[in_mode], help="Issue a new token (revokes the old one).")
    tok.add_argument("id")
    for name, text in [
        ("pause", "Refuse an agent until resumed. Nothing is lost."),
        ("resume", "Let a paused agent back in."),
        ("disable", "Same as pause (the old name)."),
    ]:
        asub.add_parser(name, parents=[in_mode], help=text).add_argument("id")
    asub.add_parser("list", parents=[in_mode], help="List agents.")
    agent.set_defaults(fn=cmd_agent)

    mode = sub.add_parser("mode", help="Modes (workspaces), such as Personal and Work.")
    msub = mode.add_subparsers(dest="mode_cmd", required=True)
    madd = msub.add_parser("add", help="Create a mode.")
    madd.add_argument("name", help="e.g. Work")
    madd.add_argument("--kind", default="work", choices=["personal", "work"])
    msub.add_parser("list", help="List modes.")
    for name, text in [("pause", "Refuse every agent and app in a mode."), ("resume", "Resume a paused mode.")]:
        msub.add_parser(name, help=text).add_argument("id", help="a mode id, e.g. work; or 'all'")
    mode.set_defaults(fn=cmd_mode)

    user = sub.add_parser("user", help="Accounts, for a hosted server (see BACKBONE_SIGNUPS).")
    usub = user.add_subparsers(dest="user_cmd", required=True)
    uadd = usub.add_parser("add", help="Create an account and print a temporary password.")
    uadd.add_argument("email")
    uadd.add_argument("--name")
    for name, text in [
        ("password", "Set a new temporary password and sign them out everywhere."),
        ("disable", "Stop an account signing in, and refuse its agents."),
        ("enable", "Let a disabled account back in."),
    ]:
        usub.add_parser(name, help=text).add_argument("email")
    urm = usub.add_parser("remove", help="Delete an account and everything in its modes.")
    urm.add_argument("email")
    urm.add_argument("--yes", action="store_true", help="Yes, delete it all.")
    usub.add_parser("list", help="List accounts.")
    user.set_defaults(fn=cmd_user)

    invite = sub.add_parser("invite", help="Print a one-time sign-up link (BACKBONE_SIGNUPS=invite).")
    invite.add_argument("--email", help="Only this address can use it.")
    invite.add_argument("--days", type=int, default=7)
    invite.set_defaults(fn=cmd_invite)

    db = sub.add_parser("db", help="Database maintenance.")
    db.add_argument("db_cmd", choices=["upgrade"])
    db.set_defaults(fn=cmd_db)

    backup = sub.add_parser("backup", help="Copy the SQLite database to a file, safely while running.")
    backup.add_argument("dest", nargs="?")
    backup.set_defaults(fn=cmd_backup)

    admin = sub.add_parser("admin-token", help="Print the console sign-in token.")
    admin.set_defaults(fn=cmd_admin_token)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    settings = load_settings()
    try:
        args.fn(args, settings)
    except HubError as e:
        sys.exit(f"error: {e.message}")


if __name__ == "__main__":  # pragma: no cover
    main()
