"""Inbound webhooks: POST /hooks/<id> turns GitHub, Azure DevOps, Databricks, Snowflake or any JSON into
threads, and /api/v1/integrations lets the owner manage them.

Every delivery must prove it knows the integration's secret, in whichever way the sender supports:
- GitHub signs the body: X-Hub-Signature-256: sha256=<HMAC-SHA256(secret, body)>.
- Azure DevOps and Databricks send HTTP Basic auth: any username, the secret as the password.
- Anything else: Authorization: Bearer <secret>, or an X-Backbone-Secret header.
Unknown or unhandled event types are acknowledged (2xx, so senders don't retry) and posted nowhere.

Phone keys (kind "capture") take {text, title?, for?, url?, id?} as JSON, a form or plain text, and are
rate-limited, since a phone is the easiest place for a key to leak. GET /capture is the page that sends them.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from backbone.chat import CHAT_KINDS
from backbone.chat import slack as slack_chat
from backbone.chat import teams as teams_chat
from backbone.db.models import Integration
from backbone.hub import Hub
from backbone.schemas import IntegrationOut
from backbone.services import accounts as accounts_svc
from backbone.services import agents as agents_svc
from backbone.services import integrations as svc
from backbone.services.errors import Forbidden
from backbone.services.integrations import Incoming

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 1_000_000
MAX_TEXT = 1500

# ---- turning payloads into words -------------------------------------------------------------------


def quote(text: Any, limit: int = MAX_TEXT) -> str:
    """Someone else's text, made safe to post: trimmed, and with @handles defused so a GitHub user
    called @claude doesn't page your agent called claude."""
    s = str(text or "").strip().replace("\r\n", "\n")
    if len(s) > limit:
        s = s[:limit].rstrip() + "…"
    return s.replace("@", "@​")


def _link(label: str, url: Any) -> str:
    return f"[{label}]({url})" if isinstance(url, str) and url.startswith("https://") else label


def _who(obj: Any) -> str:
    login = (obj or {}).get("login") or (obj or {}).get("name") or "someone"
    return f"**{quote(login, 80)}**"


def _quoted_block(text: Any) -> str:
    body = quote(text)
    return "\n\n" + "\n".join(f"> {line}" if line else ">" for line in body.split("\n")) if body else ""


def parse_github(event: str, p: dict[str, Any], delivery: str | None) -> Incoming | None:
    repo = (p.get("repository") or {}).get("full_name") or "a repo"
    action = p.get("action") or ""
    sender = _who(p.get("sender"))
    summary = f"{event} {action}".strip()

    if event == "issues" and action in {"opened", "closed", "reopened", "assigned"}:
        i = p.get("issue") or {}
        n = i.get("number")
        verb = "closed" if action == "closed" else action
        body = f"{sender} {verb} issue {_link(f'#{n}', i.get('html_url'))}: {quote(i.get('title'), 200)}"
        if action == "opened":
            body += _quoted_block(i.get("body"))
        return Incoming(f"{repo}#{n}", f"Issue {repo}#{n}: {i.get('title') or ''}", body, summary, delivery_id=delivery)

    if event == "issue_comment" and action == "created":
        i, c = p.get("issue") or {}, p.get("comment") or {}
        n = i.get("number")
        kind = "PR" if i.get("pull_request") else "Issue"
        body = f"{sender} commented on {_link(f'#{n}', c.get('html_url'))}{_quoted_block(c.get('body'))}"
        return Incoming(
            f"{repo}#{n}", f"{kind} {repo}#{n}: {i.get('title') or ''}", body, summary, delivery_id=delivery
        )

    if event == "pull_request" and action in {"opened", "reopened", "closed", "ready_for_review", "review_requested"}:
        pr = p.get("pull_request") or {}
        n = pr.get("number")
        link = _link(f"#{n}", pr.get("html_url"))
        if action == "closed":
            verb = "merged" if pr.get("merged") else "closed without merging"
        elif action == "review_requested":
            who = (p.get("requested_reviewer") or {}).get("login") or (p.get("requested_team") or {}).get("name")
            verb = f"asked {quote(who or 'someone', 80)} to review"
        else:
            verb = {"ready_for_review": "marked ready for review"}.get(action, action)
        body = f"{sender} {verb} pull request {link}: {quote(pr.get('title'), 200)}"
        if action == "opened":
            head, base = (pr.get("head") or {}).get("ref"), (pr.get("base") or {}).get("ref")
            if head and base:
                body += f" (`{quote(head, 100)}` into `{quote(base, 100)}`)"
            body += _quoted_block(pr.get("body"))
        return Incoming(f"{repo}#{n}", f"PR {repo}#{n}: {pr.get('title') or ''}", body, summary, delivery_id=delivery)

    if event == "pull_request_review" and action == "submitted":
        pr, r = p.get("pull_request") or {}, p.get("review") or {}
        n = pr.get("number")
        state = (r.get("state") or "").lower()
        verb = {"approved": "approved", "changes_requested": "requested changes on"}.get(state, "reviewed")
        body = f"{sender} {verb} {_link(f'#{n}', r.get('html_url'))}{_quoted_block(r.get('body'))}"
        urgent = state == "changes_requested"
        title = f"PR {repo}#{n}: {pr.get('title') or ''}"
        return Incoming(f"{repo}#{n}", title, body, summary, urgent=urgent, delivery_id=delivery)

    if event == "workflow_run" and action == "completed":
        run = p.get("workflow_run") or {}
        conclusion = run.get("conclusion") or "finished"
        branch = run.get("head_branch") or "?"
        prs = run.get("pull_requests") or []
        failed = conclusion in {"failure", "timed_out", "startup_failure"}
        verb = {"success": "passed", "failure": "failed", "cancelled": "was cancelled", "timed_out": "timed out"}.get(
            conclusion, conclusion
        )
        name = quote(run.get("name") or "workflow", 100)
        body = f"Workflow **{name}** {verb} on `{quote(branch, 100)}` ({_link('run', run.get('html_url'))})"
        if prs:
            n = prs[0].get("number")
            return Incoming(f"{repo}#{n}", f"PR {repo}#{n}", body, summary, urgent=failed, delivery_id=delivery)
        return Incoming(
            f"{repo} CI {branch}", f"{repo}: CI on {branch}", body, summary, urgent=failed, delivery_id=delivery
        )

    if event == "push":
        commits = p.get("commits") or []
        ref = (p.get("ref") or "").removeprefix("refs/heads/")
        if p.get("deleted") or not commits or not ref:
            return None
        who = _who(p.get("pusher"))
        lines = []
        for c in commits[:5]:
            sha = f"`{(c.get('id') or '')[:7]}`"
            first_line = (c.get("message") or "").split("\n")[0]
            lines.append(f"- {_link(sha, c.get('url'))} {quote(first_line, 120)}")
        more = f"\n- and {len(commits) - 5} more" if len(commits) > 5 else ""
        plural = "commit" if len(commits) == 1 else "commits"
        body = f"{who} pushed {len(commits)} {plural} to `{quote(ref, 100)}`\n\n" + "\n".join(lines) + more
        return Incoming(f"{repo} pushes {ref}", f"{repo}: pushes to {ref}", body, summary, delivery_id=delivery)

    if event == "release" and action == "published":
        r = p.get("release") or {}
        tag = r.get("tag_name") or r.get("name") or "a release"
        body = f"{sender} published {_link(quote(tag, 100), r.get('html_url'))}{_quoted_block(r.get('body'))}"
        return Incoming(f"{repo} releases", f"{repo}: releases", body, summary, delivery_id=delivery)

    return None


def parse_azure_devops(p: dict[str, Any]) -> Incoming | None:
    event = str(p.get("eventType") or "")
    if not event:
        return None
    res = p.get("resource") or {}
    text = (p.get("detailedMessage") or {}).get("markdown") or (p.get("message") or {}).get("markdown")
    text = text or (p.get("message") or {}).get("text") or event
    body = quote(text, 3000)
    delivery = str(p["id"]) if p.get("id") else None
    urgent = False

    if event.startswith("git.pullrequest") or "pullrequest-comment" in event:
        pr = res.get("pullRequest") or res
        repo = ((pr.get("repository") or {}).get("name")) or "repo"
        n = pr.get("pullRequestId")
        subject, title = f"{repo}!{n}", f"PR {repo}!{n}: {pr.get('title') or ''}"
    elif event.startswith("workitem."):
        n = res.get("workItemId") or res.get("id")
        fields = res.get("fields") or (res.get("revision") or {}).get("fields") or {}
        t = fields.get("System.Title")
        if isinstance(t, dict):  # workitem.updated sends {oldValue, newValue}
            t = t.get("newValue")
        if not t:
            t = ((res.get("revision") or {}).get("fields") or {}).get("System.Title")
        subject, title = f"work item {n}", f"Work item {n}: {t or ''}"
    elif event == "build.complete":
        name = (res.get("definition") or {}).get("name") or "build"
        urgent = (res.get("result") or res.get("status")) in {"failed", "partiallySucceeded"}
        subject, title = f"build {name}", f"Build: {name}"
    elif "run-state-changed" in event or "stage-state-changed" in event:
        run = res.get("run") or res
        name = (res.get("pipeline") or run.get("pipeline") or {}).get("name") or "pipeline"
        urgent = (run.get("result") or "").lower() == "failed"
        subject, title = f"pipeline {name}", f"Pipeline: {name}"
    elif event == "git.push":
        repo = (res.get("repository") or {}).get("name") or "repo"
        ref = ((res.get("refUpdates") or [{}])[0].get("name") or "").removeprefix("refs/heads/")
        subject, title = f"{repo} pushes {ref}", f"{repo}: pushes to {ref}"
    else:
        subject, title = event, f"Azure DevOps: {event}"
    return Incoming(subject, title, body, event, urgent=urgent, delivery_id=delivery)


DATABRICKS_VERBS = {
    "jobs.on_failure": "failed",
    "jobs.on_success": "succeeded",
    "jobs.on_start": "started",
    "jobs.on_duration_warning_threshold_exceeded": "is running longer than expected",
    "jobs.on_streaming_backlog_exceeded": "has a streaming backlog",
}


def parse_databricks(p: dict[str, Any]) -> Incoming | None:
    event = str(p.get("event_type") or "")
    if event.startswith("jobs."):
        job, run, task = p.get("job") or {}, p.get("run") or {}, p.get("task") or {}
        name = job.get("name") or f"job {job.get('job_id', '?')}"
        verb = DATABRICKS_VERBS.get(event, event.removeprefix("jobs.on_").replace("_", " "))
        where = (
            f" (run {run.get('run_id')}"
            + (f", task `{quote(task.get('task_key'), 100)}`" if task.get("task_key") else "")
            + ")"
        )
        body = f"Job **{quote(name, 200)}** {verb}{where if run.get('run_id') else ''}"
        urgent = event in {"jobs.on_failure", "jobs.on_streaming_backlog_exceeded"}
        delivery = f"{run.get('run_id')}:{task.get('task_key', '')}:{event}" if run.get("run_id") else None
        return Incoming(f"job {name}", f"Databricks job: {name}", body, event, urgent=urgent, delivery_id=delivery)
    return parse_generic(p, "Databricks")


def parse_generic(p: Any, label: str) -> Incoming:
    """Any JSON or text. Recognised fields: title, subject, text|message|body|markdown, url, urgent."""
    if isinstance(p, dict):
        text = next((p[k] for k in ("text", "message", "body", "markdown", "summary") if p.get(k)), None)
        subject = str(p.get("subject") or p.get("title") or "messages")
        title = str(p.get("title") or f"{label}: {subject}")
        if text is None:
            raw = json.dumps(p, separators=(",", ":"), default=str)
            body = "```\n" + raw[:MAX_TEXT].replace("```", "'''") + ("…" if len(raw) > MAX_TEXT else "") + "\n```"
        else:
            body = quote(text, 3000)
        if isinstance(p.get("url"), str):
            body += f"\n\n{_link('Open', p['url'])}"
        urgent = bool(p.get("urgent")) or str(p.get("severity", "")).lower() in {"error", "critical", "high"}
        return Incoming(subject, title, body, subject, urgent=urgent)
    return Incoming("messages", f"{label}: messages", quote(p, 3000), "message")


CAPTURE_TEXT = 4000


def parse_capture(p: Any) -> Incoming | str:
    """An idea from the owner's phone. Each one notifies (so it's in Needs you); a title starts its own
    thread, otherwise ideas stack in one. `for` names agents to address, checked against the key's list."""
    data = p if isinstance(p, dict) else {"text": p}
    text = str(data.get("text") or data.get("idea") or data.get("body") or "").strip()
    url = data.get("url") if isinstance(data.get("url"), str) and data["url"].startswith("https://") else None
    if not text and not url:
        return "nothing to post"
    title = " ".join(str(data.get("title") or "").split())[:120]
    raw_for = data.get("for") or []
    names = raw_for.replace(",", " ").split() if isinstance(raw_for, str) else raw_for
    mentions = sorted({agents_svc.normalize_id(str(n).lstrip("@")) for n in names if str(n).strip("@ ")})[:5]
    body = quote(text, CAPTURE_TEXT) if text else ""
    if url:
        body = f"{body}\n\n{_link('Link', url)}".strip()
    delivery = str(data["id"])[:100] if data.get("id") else None
    subject = f"idea {delivery or secrets.token_hex(6)}" if title else "ideas"
    return Incoming(subject, title or "Ideas", body, "idea", urgent=True, delivery_id=delivery, mentions=mentions)


def _payload(headers: dict[str, str], raw: bytes) -> Any:
    if headers.get("content-type", "").startswith("application/x-www-form-urlencoded"):
        return {k: v[0] for k, v in parse_qs(raw.decode("utf-8", "replace")).items()}
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        return raw.decode("utf-8", "replace")


def parse(kind: str, headers: dict[str, str], raw: bytes, label: str) -> Incoming | str:
    """An Incoming to post, or a short string saying why nothing was posted."""
    payload = _payload(headers, raw)
    if kind == "capture":
        return parse_capture(payload)
    if kind == "github":
        event = headers.get("x-github-event", "")
        if event == "ping":
            return "ping"
        if not isinstance(payload, dict):
            return "not JSON"
        return (
            parse_github(event, payload, headers.get("x-github-delivery"))
            or f"skipped {event} {payload.get('action') or ''}".strip()
        )
    if kind == "azure_devops":
        return (parse_azure_devops(payload) if isinstance(payload, dict) else None) or "not an Azure DevOps event"
    if kind == "databricks":
        return parse_databricks(payload) if isinstance(payload, dict) else parse_generic(payload, label)
    return parse_generic(payload, label)


# ---- checking the secret -----------------------------------------------------------------------------


def verified(secret: str, headers: dict[str, str], raw: bytes) -> bool:
    sig = headers.get("x-hub-signature-256", "")
    if sig.startswith("sha256="):
        expected = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return hmac.compare_digest(sig[7:].strip().lower(), expected)
    candidates = [headers.get("x-backbone-secret", "")]
    auth = headers.get("authorization", "")
    scheme, _, value = auth.partition(" ")
    if scheme.lower() == "bearer":
        candidates.append(value.strip())
    elif scheme.lower() == "basic":
        try:
            user, _, password = base64.b64decode(value.strip()).decode("utf-8").partition(":")
            candidates.append(password or user)
        except (binascii.Error, UnicodeDecodeError):
            pass
    return any(c and hmac.compare_digest(c.encode(), secret.encode()) for c in candidates)


# ---- routes ------------------------------------------------------------------------------------------


def webhook_route(hub: Hub) -> Route:
    async def receive(request: Request) -> Response:
        integration_id = request.path_params["integration_id"]
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Too large."}, status_code=413)
        raw = await request.body()
        if len(raw) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Too large."}, status_code=413)
        headers = {k.lower(): v for k, v in request.headers.items()}
        secret_key = hub.settings.effective_secret_key
        async with hub.db.session() as s:
            integration = await s.get(Integration, integration_id)
            chat = integration.kind if integration is not None and integration.kind in CHAT_KINDS else None
            paused = integration is not None and (
                integration.paused_at is not None or integration.workspace_id in hub.paused_workspaces
            )
        if chat:
            # Slack and Teams sign requests their own way; each module checks before reading anything.
            if paused:
                return JSONResponse({"ok": True, "type": "message", "text": "Backbone is paused right now."})
            if chat == "slack":
                return await slack_chat.handle(hub, integration_id, headers, raw)
            if chat == "teams":
                return await teams_chat.handle(hub, integration_id, headers, raw)
            return JSONResponse({"detail": "Unknown hook or bad signature."}, status_code=401)
        async with hub.db.session() as s:
            integration = await s.get(Integration, integration_id)
            if integration is None or not verified(svc.secret_for(secret_key, integration), headers, raw):
                # Same answer for "no such hook" and "wrong secret", so ids can't be probed.
                return JSONResponse({"detail": "Unknown hook or bad signature."}, status_code=401)
            await hub.maybe_refresh_workspaces()
            if integration.paused_at is not None or integration.workspace_id in hub.paused_workspaces:
                return JSONResponse({"ok": True, "posted": False, "why": "paused by the owner"}, status_code=202)
            if integration.kind == "capture" and not hub.capture_limit.allow(integration.id):
                wait = hub.capture_limit.retry_after(integration.id)
                return JSONResponse(
                    {"detail": f"That's a lot of ideas for one hour. Try again in {max(1, wait // 60)} minutes."},
                    status_code=429,
                    headers={"Retry-After": str(wait)},
                )
            label = svc.KINDS.get(integration.kind, ("Webhook",))[0]
            event = parse(integration.kind, headers, raw, label)
            if isinstance(event, str):
                await svc.touch(s, integration, event)
                return JSONResponse({"ok": True, "posted": False, "why": event}, status_code=202)
            thread_id = await svc.deliver(s, integration, event)
        return JSONResponse({"ok": True, "posted": True, "thread_id": thread_id})

    return Route("/hooks/{integration_id}", receive, methods=["POST"])


def capture_page() -> Route:
    """The page a phone keeps on its home screen. It holds only the phone key, so it can send and never read."""
    page = Path(__file__).parent / "web" / "static" / "capture.html"

    async def serve(request: Request) -> Response:
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    return Route("/capture", serve, methods=["GET"])


router = APIRouter(prefix="/api/v1/integrations")


class IntegrationIn(BaseModel):
    kind: str = Field(description="github, azure_devops, databricks, snowflake, generic or capture")
    name: str | None = None
    notify: list[str] = []
    agents: list[str] = Field(default=[], description="Phone keys only: agents an idea may be addressed to.")


class IntegrationPatch(BaseModel):
    name: str | None = None
    notify: list[str] | None = None
    paused: bool | None = None
    new_secret: bool = False
    agents: list[str] | None = None


def _owner(request: Request) -> tuple[Hub, str, str, str]:
    actor = request.state.actor
    if not actor.is_admin:
        raise Forbidden("Only the owner manages integrations.")
    hub: Hub = request.app.state.hub
    base = hub.settings.public_base(request.url.scheme, request.headers.get("host"))
    return hub, actor.workspace_id, base, hub.settings.effective_secret_key


@router.get("")
async def list_integrations(request: Request) -> dict[str, list[IntegrationOut]]:
    hub, ws, base, key = _owner(request)
    async with hub.db.session() as s:
        return {"integrations": [svc.integration_out(i, base=base, server_key=key) for i in await svc.list_all(s, ws)]}


@router.post("", status_code=201)
async def create_integration(body: IntegrationIn, request: Request) -> IntegrationOut:
    hub, ws, base, key = _owner(request)
    async with hub.db.session() as s:
        await accounts_svc.check_agent_quota(s, hub.settings, ws)  # each integration posts as its own agent
        i = await svc.create(s, ws, body.kind, body.name, body.notify, agents=body.agents)
        return svc.integration_out(i, base=base, server_key=key)


@router.patch("/{integration_id}")
async def update_integration(integration_id: str, body: IntegrationPatch, request: Request) -> IntegrationOut:
    hub, ws, base, key = _owner(request)
    async with hub.db.session() as s:
        i = await svc.update(
            s,
            ws,
            integration_id,
            name=body.name,
            notify=body.notify,
            paused=body.paused,
            new_secret=body.new_secret,
            agents=body.agents,
        )
        return svc.integration_out(i, base=base, server_key=key)


@router.delete("/{integration_id}", status_code=204)
async def delete_integration(integration_id: str, request: Request) -> Response:
    hub, ws, _, _ = _owner(request)
    async with hub.db.session() as s:
        await svc.delete(s, ws, integration_id)
    return Response(status_code=204)
