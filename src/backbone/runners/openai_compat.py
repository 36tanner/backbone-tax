"""Wake on an OpenAI-compatible chat completions API: OpenAI, xAI (Grok), or a local server such as
Ollama. Same tool loop as the Claude runner, over the same in-process tools.

Keys come from the server's environment and go only to the endpoint the operator set for them
(BACKBONE_OPENAI_BASE_URL for OPENAI, api.x.ai for XAI). A custom endpoint gets no key.
"""

from __future__ import annotations

import json
from typing import Any

import httpx2

from backbone.runners import RunResult, WakeContext, clip
from backbone.services import wake as wake_svc
from backbone.services.errors import Invalid

TIMEOUT_SECONDS = 300.0


def _functions(specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {"name": s["name"], "description": s["description"], "parameters": s["input_schema"]},
        }
        for s in specs
    ]


def _add_usage(result: RunResult, usage: dict[str, Any] | None) -> None:
    usage = usage or {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
    result.input_tokens += max(0, (usage.get("prompt_tokens") or 0) - cached)
    result.cache_read_tokens += cached
    result.output_tokens += usage.get("completion_tokens") or 0


async def run(ctx: WakeContext) -> RunResult:
    cfg = ctx.config
    base, key = wake_svc.provider_endpoint(ctx.keys, cfg)
    provider = cfg.get("provider", "openai")
    if provider != "ollama" and not key:
        if ctx.keys.hosted:
            return RunResult("failed", f"No {provider} key. Add yours on the Account page.")
        env = (
            "BACKBONE_XAI_API_KEY (or XAI_API_KEY)"
            if provider == "xai"
            else "BACKBONE_OPENAI_API_KEY (or OPENAI_API_KEY)"
        )
        return RunResult("failed", f"No key for {provider}. Set {env} on the server.")
    try:
        await wake_svc.check_endpoint(ctx.keys, cfg)  # the name may point somewhere else since it was saved
    except Invalid as e:
        return RunResult("failed", e.message)
    result = RunResult(model=cfg["model"])
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    tools = _functions(await ctx.tools.specs())
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": ctx.system_prompt()},
        {"role": "user", "content": ctx.user_prompt()},
    ]
    max_turns = int(cfg.get("max_turns") or 12)

    async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDS, headers=headers) as client:
        while True:
            try:
                r = await client.post(
                    f"{base}/chat/completions",
                    json={"model": cfg["model"], "messages": messages, "tools": tools, "tool_choice": "auto"},
                )
            except httpx2.HTTPError as e:
                result.status, result.detail = "failed", f"Couldn't reach {base}: {type(e).__name__}"
                return result
            if r.status_code != 200:
                result.status, result.detail = "failed", f"{provider} answered HTTP {r.status_code}: {r.text[:300]}"
                return result
            data = r.json()
            _add_usage(result, data.get("usage"))
            result.model = data.get("model") or result.model
            choice = (data.get("choices") or [{}])[0]
            message = choice.get("message") or {}
            calls = message.get("tool_calls") or []
            if not calls:
                if choice.get("finish_reason") == "length":
                    result.status, result.detail = "failed", "Stopped early (length)."
                else:
                    result.detail = clip(message.get("content") or "", 500) or "Finished."
                return result
            if result.turns >= max_turns:
                result.status, result.detail = "failed", f"Stopped at the limit of {max_turns} tool turns."
                return result
            result.turns += 1
            messages.append({"role": "assistant", "content": message.get("content"), "tool_calls": calls})
            for call in calls:
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                    text, is_error = await ctx.tools.call(
                        ctx.actor, fn.get("name", ""), args if isinstance(args, dict) else {}
                    )
                except json.JSONDecodeError:
                    text, is_error = "The arguments weren't valid JSON.", True
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": f"Error: {text}" if is_error else text or "OK",
                    }
                )
