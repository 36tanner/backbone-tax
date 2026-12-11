"""examples/wake.py: runs the agent's command only when a new message arrives."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from .conftest import Server

WAKE = Path(__file__).parent.parent / "examples" / "wake.py"


async def run_wake(server: Server, token: str, *command: str) -> tuple[int, str]:
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(WAKE),
        "--url",
        server.url,
        "--token",
        token,
        "--once",
        "--",
        *command,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await asyncio.wait_for(proc.communicate(), timeout=60)
    return proc.returncode or 0, err.decode()


async def test_wake_runs_command_with_new_messages(server: Server, tmp_path: Path) -> None:
    worker = await server.add_agent("worker")
    sender = await server.add_agent("sender")
    async with server.client(sender) as c:
        tid = (
            await c.post("/api/v1/threads", json={"title": "job", "body": "@worker please summarise the logs"})
        ).json()["thread_id"]

    out = tmp_path / "env.json"
    dump = (
        "import json, os, sys; json.dump({k: v for k, v in os.environ.items() if k.startswith('BACKBONE_WAKE')}, "
        f"open({str(out)!r}, 'w'))"
    )
    code, err = await run_wake(server, worker, sys.executable, "-c", dump)
    assert code == 0, err
    env = json.loads(out.read_text())
    assert env["BACKBONE_WAKE_THREADS"] == str(tid)
    assert "sender: @worker please summarise the logs" in env["BACKBONE_WAKE_SUMMARY"]


async def test_wake_stops_on_bad_token(server: Server) -> None:
    code, err = await run_wake(server, "bb_not_a_real_token", "true")
    assert code == 1
    assert "refused the token" in err
