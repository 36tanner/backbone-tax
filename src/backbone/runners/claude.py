"""Wake on the Claude API: a short tool loop over the hub's own tools, run as the woken agent.

Credentials: BACKBONE_ANTHROPIC_API_KEY, else whatever the Anthropic SDK finds (ANTHROPIC_API_KEY,
or a profile from `ant auth login`). The system prompt and tool list are identical across runs and
turns, so prompt caching keeps repeat wake-ups cheap.
"""

from __future__ import annotations

from typing import Any

import anthropic
from anthropic import AsyncAnthropic

from backbone.runners import RunResult, WakeContext, clip
from backbone.services import wake as wake_svc

MAX_TOKENS = 16000
# On a refusal, the API retries on the model's default fallback (a no-op on models without one).
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Blocks that must not be echoed from before a mid-output fallback boundary.
PRE_FALLBACK_DROP = {"thinking", "redacted_thinking", "tool_use", "server_tool_use"}


def _after_fallback(content: list[Any]) -> tuple[list[Any], list[Any]]:
    """(blocks to send back, tool calls to run). Everything goes back unchanged, thinking included,
    except model-internal blocks from before the last fallback boundary, which the API rejects."""
    cut = max((i for i, b in enumerate(content) if b.type == "fallback"), default=-1)
    echo = [b for i, b in enumerate(content) if i >= cut or b.type not in PRE_FALLBACK_DROP]
    calls = [b for i, b in enumerate(content) if i > cut and b.type == "tool_use"]
    return echo, calls


def _add_usage(result: RunResult, usage: Any) -> None:
    result.input_tokens += usage.input_tokens or 0
    result.output_tokens += usage.output_tokens or 0
    result.cache_read_tokens += usage.cache_read_input_tokens or 0
    result.cache_write_tokens += usage.cache_creation_input_tokens or 0


async def run(ctx: WakeContext) -> RunResult:
    cfg = ctx.config
    model = cfg.get("model") or wake_svc.DEFAULT_CLAUDE_MODEL
    key = ctx.keys.anthropic
    if ctx.keys.hosted and not key:  # never fall back to the server's own credentials for an account
        return RunResult("failed", "No Anthropic key. Add yours on the Account page.", model=model)
    result = RunResult(model=model)
    options: dict[str, Any] = {"betas": [FALLBACK_BETA], "fallbacks": "default"}
    if cfg.get("effort"):
        options["output_config"] = {"effort": cfg["effort"]}
    tools = await ctx.tools.specs()
    system = [{"type": "text", "text": ctx.system_prompt()}]
    messages: list[dict[str, Any]] = [{"role": "user", "content": ctx.user_prompt()}]
    max_turns = int(cfg.get("max_turns") or 12)

    try:
        async with AsyncAnthropic(api_key=key) if key else AsyncAnthropic() as client:
            while True:
                response = await client.beta.messages.create(
                    model=model,
                    max_tokens=MAX_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                    cache_control={"type": "ephemeral"},
                    **options,
                )
                _add_usage(result, response.usage)
                result.model = response.model or model
                echo, calls = _after_fallback(list(response.content))
                reason = response.stop_reason

                if reason == "pause_turn":
                    messages.append({"role": "assistant", "content": echo})
                    continue
                if reason == "tool_use" and calls:
                    if result.turns >= max_turns:
                        result.status, result.detail = "failed", f"Stopped at the limit of {max_turns} tool turns."
                        return result
                    result.turns += 1
                    messages.append({"role": "assistant", "content": echo})
                    outputs = []
                    for call in calls:
                        text, is_error = await ctx.tools.call(ctx.actor, call.name, call.input)
                        outputs.append(
                            {
                                "type": "tool_result",
                                "tool_use_id": call.id,
                                "content": text or "OK",
                                "is_error": is_error,
                            }
                        )
                    messages.append({"role": "user", "content": outputs})
                    continue

                final = "".join(b.text for b in echo if b.type == "text")
                if reason == "refusal":
                    details = response.stop_details
                    category = getattr(details, "category", None) if details else None
                    result.status = "failed"
                    result.detail = f"Claude declined{f' ({category})' if category else ''}."
                elif reason in ("end_turn", "stop_sequence"):
                    result.detail = clip(final, 500) or "Finished."
                else:  # max_tokens, model_context_window_exceeded
                    result.status, result.detail = "failed", f"Stopped early ({reason})."
                return result
    except anthropic.AuthenticationError:
        result.status, result.detail = "failed", "The Anthropic key was rejected. Check BACKBONE_ANTHROPIC_API_KEY."
    except anthropic.PermissionDeniedError as e:
        result.status, result.detail = "failed", f"The Anthropic key isn't allowed to do this: {e.message}"
    except anthropic.NotFoundError:
        result.status, result.detail = "failed", f"Unknown model '{model}'."
    except anthropic.RateLimitError:
        result.status, result.detail = (
            "failed",
            "Rate limited by the Claude API, even after retries. It'll work next time.",
        )
    except anthropic.APIStatusError as e:
        result.status, result.detail = "failed", f"Claude API error {e.status_code}: {e.message}"
    except anthropic.APIConnectionError:
        result.status, result.detail = "failed", "Couldn't reach the Claude API."
    except TypeError as e:  # no credentials at all: the SDK can't build an auth header
        if "authentication" not in str(e).lower():
            raise
        result.status = "failed"
        result.detail = "No Anthropic credentials. Set BACKBONE_ANTHROPIC_API_KEY (or ANTHROPIC_API_KEY)."
    return result
