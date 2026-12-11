"""Wake by webhook: POST a signed JSON body to the owner's URL (a serverless function, a CI dispatch,
an automation tool). The body carries a short-lived wake token so the receiver can act as the agent
without storing a Backbone token."""

from __future__ import annotations

import json

import httpx2

from backbone.runners import RunResult, WakeContext
from backbone.services import wake as wake_svc
from backbone.services.errors import Invalid

TIMEOUT_SECONDS = 15.0
DEFAULT_COOLDOWN_SECONDS = 30 * 60


def _retry_after(value: str | None) -> int:
    try:
        return int(float(value or ""))
    except ValueError:
        return DEFAULT_COOLDOWN_SECONDS


async def run(ctx: WakeContext) -> RunResult:
    settings = ctx.hub.settings
    token, expires = ctx.token()
    payload = {
        "event": "wake",
        "run_id": ctx.run_id,
        "agent": ctx.actor.id,
        "mode": ctx.actor.workspace_id,
        "reason": ctx.reason,
        "threads": ctx.threads,
        "messages": ctx.messages,
        "hub_url": settings.base_url,
        "mcp_url": f"{settings.base_url}/mcp",
        "token": token,
        "token_expires_at": expires.isoformat(),
    }
    body = json.dumps(payload, separators=(",", ":")).encode()
    secret = wake_svc.secret_for(settings, ctx.actor.workspace_id, ctx.actor.id, ctx.config.get("salt", ""))
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Backbone-Wake/1",
        "X-Backbone-Event": "wake",
        "X-Backbone-Delivery": str(ctx.run_id),
        "X-Backbone-Signature": wake_svc.sign_body(secret, body),
    }
    if ctx.config.get("bearer"):  # e.g. a Grok Bot routine's webhook key
        headers["Authorization"] = f"Bearer {ctx.config['bearer']}"
    try:
        await wake_svc.check_endpoint(ctx.keys, ctx.config)  # the name may point somewhere else since it was saved
    except Invalid as e:
        return RunResult("failed", e.message)
    try:
        async with httpx2.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=False) as client:
            r = await client.post(ctx.config["url"], content=body, headers=headers)
    except httpx2.HTTPError as e:
        return RunResult("failed", f"Couldn't reach the webhook: {type(e).__name__}: {e}")
    if 200 <= r.status_code < 300:
        return RunResult("done", f"Delivered (HTTP {r.status_code}).")
    if r.status_code == 429:
        wait = _retry_after(r.headers.get("retry-after"))
        return RunResult(
            "failed",
            f"The runner is out of usage for now (HTTP 429); waking pauses for {max(1, wait // 60)} min. "
            f"{r.text[:200]}",
            cooldown_seconds=wait,
        )
    return RunResult("failed", f"The webhook answered HTTP {r.status_code}: {r.text[:300]}")
