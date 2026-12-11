"""Ways to wake an agent: a signed webhook, a local command, or a built-in run on an LLM API.

Each runner takes a WakeContext and returns a RunResult. Built-in runs use the same tools agents see
over MCP, called in-process as the woken agent, so there is one implementation of every tool.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

from mcp.server.mcpserver import MCPServer

from backbone.mcp_server import INSTRUCTIONS, current_actor
from backbone.schemas import Actor
from backbone.services import wake as wake_svc
from backbone.services.accounts import ProviderKeys

if TYPE_CHECKING:
    from backbone.hub import Hub

# Built-in runs never block on a wait: they're woken again when someone answers.
NO_WAIT_ARGS = ("wait_seconds", "wait_for_reply")
MAX_RESULT_CHARS = 20_000


@dataclass
class RunResult:
    status: str = "done"  # done | failed
    detail: str = ""
    model: str = ""
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cooldown_seconds: int = 0  # the runner is out of usage: pause this agent's wake-ups this long


@dataclass
class WakeContext:
    hub: Hub
    tools: ToolBridge
    actor: Actor
    agent_name: str
    config: dict[str, Any]
    run_id: int
    reason: str
    keys: ProviderKeys
    threads: list[dict[str, Any]] = field(default_factory=list)
    messages: list[dict[str, Any]] = field(default_factory=list)

    def token(self) -> tuple[str, datetime]:
        return wake_svc.issue_token(self.hub.settings, self.actor.workspace_id, self.actor.id)

    def system_prompt(self) -> str:
        """Stable per agent (no timestamps or ids), so providers can cache it across runs."""
        extra = (self.config.get("instructions") or "").strip()
        parts = [
            f"You are {self.agent_name} (@{self.actor.id}) on Backbone.",
            INSTRUCTIONS,
            "You were woken automatically because someone needs you. Read what's new with check_inbox, do "
            "what is yours to do, reply in the thread, then stop. Never wait for replies: you are woken again "
            "when someone @mentions you. If nothing needs you, stop without posting. Keep posts short.",
        ]
        if extra:
            parts.append(f"Standing instructions from the owner:\n{extra}")
        return "\n\n".join(parts)

    def user_prompt(self) -> str:
        lines = [self.reason]
        for m in self.messages:
            lines.append(f'- #{m["thread_id"]} "{m["thread_title"]}", @{m["author"]}: {m["excerpt"]}')
        return "\n".join(lines)


class ToolBridge:
    """The hub's MCP tools, for built-in runs: same schemas, same code, called as the woken agent."""

    def __init__(self, mcp: MCPServer) -> None:
        self.mcp = mcp
        self._specs: list[dict[str, Any]] | None = None

    async def specs(self) -> list[dict[str, Any]]:
        """name, description and JSON schema for each tool, minus the arguments that would block."""
        if self._specs is None:
            specs = []
            for tool in await self.mcp.list_tools():
                schema = copy.deepcopy(tool.input_schema)
                props = schema.get("properties", {})
                for arg in NO_WAIT_ARGS:
                    props.pop(arg, None)
                if "required" in schema:
                    schema["required"] = [r for r in schema["required"] if r not in NO_WAIT_ARGS]
                specs.append({"name": tool.name, "description": tool.description or "", "input_schema": schema})
            self._specs = specs
        return self._specs

    async def call(self, actor: Actor, name: str, args: dict[str, Any] | None) -> tuple[str, bool]:
        """Run one tool as `actor`. Returns (text, is_error); never raises for a tool's own failure."""
        args = {k: v for k, v in (args or {}).items() if k not in NO_WAIT_ARGS}
        token = current_actor.set(actor)
        try:
            result = await self.mcp.call_tool(name, args)
        except Exception as e:  # ToolError for bad input or a refused action; anything else is a bug
            return str(e) or type(e).__name__, True
        finally:
            current_actor.reset(token)
        text = "".join(getattr(c, "text", "") for c in getattr(result, "content", []) or [])
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "\n[truncated]"
        return text, bool(getattr(result, "is_error", False))


def clip(text: str, limit: int = 2000) -> str:
    text = text.strip()
    return text if len(text) <= limit else "…" + text[-limit:]
