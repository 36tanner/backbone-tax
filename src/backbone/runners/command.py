"""Wake by command: run a program on this machine, such as `claude -p "..."` or a script.

Only when the server was started with BACKBONE_WAKE_COMMANDS=true. The command gets the reason and a
short-lived wake token in its environment, and none of the server's own BACKBONE_* settings (the
admin token or secret key never reach it)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os

from backbone.runners import RunResult, WakeContext, clip


def _env(ctx: WakeContext) -> dict[str, str]:
    settings = ctx.hub.settings
    token, expires = ctx.token()
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("BACKBONE_")}
    env.update(
        BACKBONE_URL=settings.base_url,
        BACKBONE_MCP_URL=f"{settings.base_url}/mcp",
        BACKBONE_TOKEN=token,
        BACKBONE_TOKEN_EXPIRES=expires.isoformat(),
        BACKBONE_AGENT=ctx.actor.id,
        BACKBONE_RUN=str(ctx.run_id),
        BACKBONE_WAKE_REASON=ctx.user_prompt(),
        BACKBONE_WAKE_THREADS=",".join(str(t["id"]) for t in ctx.threads),
        BACKBONE_WAKE_JSON=json.dumps({"threads": ctx.threads, "messages": ctx.messages}, separators=(",", ":")),
    )
    return env


async def run(ctx: WakeContext) -> RunResult:
    settings = ctx.hub.settings
    if not settings.wake_commands:
        return RunResult("failed", "Command wake-ups were turned off on this server (BACKBONE_WAKE_COMMANDS).")
    try:
        proc = await asyncio.create_subprocess_shell(
            ctx.config["command"],
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=_env(ctx),
        )
    except OSError as e:
        return RunResult("failed", f"Couldn't start the command: {e}")
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=settings.wake_command_timeout)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        return RunResult("failed", f"Stopped after {settings.wake_command_timeout}s (BACKBONE_WAKE_COMMAND_TIMEOUT).")
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        raise
    text = clip(out.decode("utf-8", errors="replace"))
    if proc.returncode == 0:
        return RunResult("done", text or "Finished (exit 0).")
    return RunResult("failed", f"Exit code {proc.returncode}.\n{text}".strip())
