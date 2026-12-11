"""Command line: `backbone serve`, `backbone agent add claude-code`, `backbone backup`, ..."""

from __future__ import annotations

import argparse
import asyncio
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path

from backbone import __version__
from backbone.config import Settings, load_settings
from backbone.db.engine import Database
from backbone.schemas import DEFAULT_WORKSPACE
from backbone.services import agents as agents_svc
from backbone.services.errors import HubError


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
            await agents_svc.ensure_workspace(s, DEFAULT_WORKSPACE, "Default")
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


def cmd_agent(args: argparse.Namespace, settings: Settings) -> None:
    if args.agent_cmd == "add":
        created = asyncio.run(
            _with_db(
                settings,
                lambda s: agents_svc.create_agent(
                    s, DEFAULT_WORKSPACE, args.id, args.name, args.kind, args.description or ""
                ),
            )
        )
        print(_connect_help(settings, created.agent.id, created.token))
    elif args.agent_cmd == "token":
        created = asyncio.run(_with_db(settings, lambda s: agents_svc.rotate_token(s, DEFAULT_WORKSPACE, args.id)))
        print(_connect_help(settings, created.agent.id, created.token))
        print("The previous token stops working within 10 seconds.")
    elif args.agent_cmd == "disable":
        asyncio.run(
            _with_db(settings, lambda s: agents_svc.update_agent(s, DEFAULT_WORKSPACE, args.id, is_active=False))
        )
        print(f"Disabled {args.id}. Re-enable it by issuing a new token: backbone agent token {args.id}")
    else:
        agents = asyncio.run(
            _with_db(settings, lambda s: agents_svc.list_agents(s, DEFAULT_WORKSPACE, include_inactive=True))
        )
        for a in agents:
            seen = a.last_seen_at.strftime("%Y-%m-%d %H:%M") if a.last_seen_at else "never"
            state = "" if a.is_active else "  (disabled)"
            print(f"{a.id:<20} {a.kind:<6} open tasks: {a.open_tasks:<3} last seen: {seen}{state}")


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
    add = asub.add_parser("add", help="Register an agent and print its token.")
    add.add_argument("id", help="Short id used in @mentions, e.g. claude-code, grok")
    add.add_argument("--name")
    add.add_argument("--kind", default="agent", choices=sorted(agents_svc.KINDS))
    add.add_argument("--description")
    tok = asub.add_parser("token", help="Issue a new token (revokes the old one).")
    tok.add_argument("id")
    dis = asub.add_parser("disable", help="Revoke an agent's access.")
    dis.add_argument("id")
    asub.add_parser("list", help="List agents.")
    agent.set_defaults(fn=cmd_agent)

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
