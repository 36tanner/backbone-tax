"""Backbone runner: wakes headless coding agents (Claude Code, Grok Build) when Backbone pings them.

Backbone's webhook wake-up POSTs here (one URL per agent: /wake/<agent>). The runner checks the
signature, answers 202 at once, then runs the agent's CLI with a short prompt and Backbone as its MCP
server, signed in with your own plan (claude setup-token / grok login). One run per agent at a time,
a global limit on parallel runs, and when a CLI says the plan is out of usage the runner answers 429
with Retry-After, so Backbone pauses that agent instead of retrying.

Standard library only. Config: RUNNER_CONFIG (default /config/runner.json), see runner.example.json.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

log = logging.getLogger("runner")

CONFIG_PATH = Path(os.environ.get("RUNNER_CONFIG", "/config/runner.json"))
LOG_DIR = Path(os.environ.get("RUNNER_LOG_DIR", "/config/logs"))
PORT = int(os.environ.get("RUNNER_PORT", "8100"))
MAX_BODY = 256 * 1024
LIMIT_PATTERNS = re.compile(
    r"usage limit|limit reached|rate.?limit|out of (usage|credits)|quota|weekly (pool|limit)|429", re.IGNORECASE
)
DEFAULT_ALLOWED = (
    "mcp__backbone,Read,Edit,Write,Glob,Grep,"
    "Bash(git status:*),Bash(git diff:*),Bash(git log:*),Bash(git add:*),Bash(git commit:*),"
    "Bash(git checkout:*),Bash(git switch:*),Bash(git fetch:*),Bash(git pull:*),Bash(git push:*),"
    "Bash(uv run:*),Bash(make:*),Bash(npm test:*),Bash(npm run:*),Bash(ls:*)"
)

PROMPT = """You are @{agent} on Backbone, woken automatically: {reason}
New messages:
{messages}

Use the backbone MCP tools. Call check_inbox, read only what you need (don't reread whole threads), \
do your part, then post one short reply in the thread. If someone else should act, @mention them. \
Never wait for replies: you'll be woken again when someone @mentions you. If nothing needs you, stop \
without posting. Keep it cheap: small context, few tool calls, no exploring for its own sake.{extra}"""


def load_config() -> dict[str, Any]:
    cfg = json.loads(CONFIG_PATH.read_text())
    cfg.setdefault("concurrency", 1)
    cfg.setdefault("agents", {})
    return cfg


class State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.busy: set[str] = set()
        self.pending: dict[str, dict[str, Any]] = {}  # agent -> the latest wake-up that came in during a run
        self.cooldown: dict[str, float] = {}  # agent -> unix time waking may resume
        self.failures: dict[str, int] = {}
        self.slots = threading.BoundedSemaphore(max(1, int(load_config()["concurrency"])))


STATE = State()


def verify(secret: str, body: bytes, signature: str) -> bool:
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def build_prompt(agent: str, wake: dict[str, Any], extra: str) -> str:
    lines = [
        f'- #{m.get("thread_id")} "{m.get("thread_title", "")}", @{m.get("author")}: {m.get("excerpt", "")}'
        for m in wake.get("messages") or []
    ]
    return PROMPT.format(
        agent=agent,
        reason=wake.get("reason", ""),
        messages="\n".join(lines) or "(none: check your inbox)",
        extra=f"\n\nStanding instructions from the owner:\n{extra}" if extra else "",
    )


def claude_command(a: dict[str, Any], prompt: str, mcp_file: str) -> list[str]:
    cmd = ["claude", "-p", prompt, "--output-format", "json", "--mcp-config", mcp_file, "--strict-mcp-config"]
    cmd += ["--max-turns", str(a.get("max_turns", 25))]
    if a.get("model"):
        cmd += ["--model", a["model"]]
    cmd += ["--permission-mode", a.get("permission_mode", "acceptEdits")]
    cmd += ["--allowedTools", a.get("allowed_tools", DEFAULT_ALLOWED)]
    return cmd


def grok_command(a: dict[str, Any], prompt: str, _mcp_file: str) -> list[str]:
    # Grok Build reads its MCP servers from its own config (grok mcp add ...), set up once with this
    # agent's Backbone token; see README. Model and turn limits follow the account.
    return [*(a.get("command") or ["grok", "-p"]), prompt]


def parse_claude(out: str) -> dict[str, Any]:
    for line in reversed(out.strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("type") == "result":
            return data
    return {}


def api(hub: str, token: str, path: str, body: dict[str, Any]) -> None:
    if not hub.startswith(("http://", "https://")):
        return
    req = urllib.request.Request(  # noqa: S310 (http(s) only, checked above)
        f"{hub}/api/v1{path}",
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        urllib.request.urlopen(req, timeout=20).read()  # noqa: S310
    except (urllib.error.URLError, TimeoutError) as e:
        log.warning("couldn't reach Backbone at %s: %s", path, e)


def cool_down(agent: str, minutes: float, why: str) -> None:
    with STATE.lock:
        STATE.cooldown[agent] = time.time() + minutes * 60
    log.warning("%s cooling down %.0f min: %s", agent, minutes, why)


def run(agent: str, a: dict[str, Any], wake: dict[str, Any]) -> None:
    hub = os.environ.get("RUNNER_HUB_URL") or wake["hub_url"]
    token = wake["token"]
    run_id = wake.get("run_id")
    first_thread = (wake.get("threads") or [{}])[0].get("id")
    prompt = build_prompt(agent, wake, a.get("instructions", ""))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(
            {
                "mcpServers": {
                    "backbone": {"type": "http", "url": f"{hub}/mcp", "headers": {"Authorization": f"Bearer {token}"}}
                }
            },
            f,
        )
        mcp_file = f.name
    cli = a.get("cli", "claude")
    cmd = (claude_command if cli == "claude" else grok_command)(a, prompt, mcp_file)
    env = {k: v for k, v in os.environ.items() if not k.startswith("RUNNER_")}
    env.update(BACKBONE_URL=hub, BACKBONE_TOKEN=token, BACKBONE_AGENT=agent)
    started = time.time()
    try:
        proc = subprocess.run(  # noqa: S603 (the CLI and args come from the owner's config)
            cmd,
            cwd=a.get("workdir") or None,
            env=env,
            capture_output=True,
            text=True,
            timeout=int(a.get("timeout_minutes", 20)) * 60,
        )
        out, code = proc.stdout + proc.stderr, proc.returncode
    except subprocess.TimeoutExpired as e:
        out, code = f"{e.stdout or ''}\nStopped after {a.get('timeout_minutes', 20)} minutes.", -1
    except OSError as e:
        out, code = f"Couldn't start {cmd[0]}: {e}", -1
    finally:
        os.unlink(mcp_file)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    (LOG_DIR / f"{agent}-{run_id}.log").write_text(out[-200_000:])

    result = parse_claude(out) if cli == "claude" else {}
    text = str(result.get("result") or out[-2000:])
    failed = code != 0 or result.get("is_error")
    log.info("%s run %s finished in %.0fs (exit %s)", agent, run_id, time.time() - started, code)

    if cli == "claude" and result.get("usage"):
        u = result["usage"]
        api(
            hub,
            token,
            "/usage",
            {
                "model": (next(iter(result.get("modelUsage") or {}), "") or a.get("model", ""))[:64],
                "input_tokens": int(u.get("input_tokens", 0)),
                "output_tokens": int(u.get("output_tokens", 0)),
                "cache_read_tokens": int(u.get("cache_read_input_tokens", 0)),
                "cache_write_tokens": int(u.get("cache_creation_input_tokens", 0)),
                "cost_usd": float(result.get("total_cost_usd") or 0),
                "thread_id": first_thread,
                "idempotency_key": f"runner-{agent}-{run_id}",
            },
        )

    if failed and LIMIT_PATTERNS.search(text):
        cool_down(agent, float(a.get("limit_cooldown_minutes", 60)), text[:200])
        note = "I'm out of plan usage for now, so I'll pick this up after it resets."
    elif failed:
        n = STATE.failures[agent] = STATE.failures.get(agent, 0) + 1
        if n >= 2:
            cool_down(agent, min(240, 5 * 2 ** (n - 2)), "repeated failures")
        note = f"My run stopped early ({text.strip().splitlines()[-1][:200] if text.strip() else 'no output'})."
    else:
        STATE.failures[agent] = 0
        note = ""
    if note and first_thread:
        api(hub, token, f"/threads/{first_thread}/messages", {"body": f"[runner] {note}"})


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: dict[str, Any], headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        if self.path == "/healthz":
            with STATE.lock:
                return self._send(
                    200,
                    {
                        "ok": True,
                        "busy": sorted(STATE.busy),
                        "cooling": {k: int(v - time.time()) for k, v in STATE.cooldown.items() if v > time.time()},
                    },
                )
        self._send(404, {"error": "not found"})

    def do_POST(self) -> None:
        m = re.fullmatch(r"/wake/([a-z0-9][a-z0-9_.-]{0,40})", self.path)
        if not m:
            return self._send(404, {"error": "not found"})
        agent = m.group(1)
        a = load_config()["agents"].get(agent)
        length = int(self.headers.get("content-length") or 0)
        if not a or length > MAX_BODY:
            return self._send(404, {"error": "unknown agent"})
        body = self.rfile.read(length)
        if not verify(a["secret"], body, self.headers.get("x-backbone-signature", "")):
            return self._send(401, {"error": "bad signature"})
        wake = json.loads(body)
        if wake.get("agent") != agent:
            return self._send(400, {"error": "agent mismatch"})
        with STATE.lock:
            until = STATE.cooldown.get(agent, 0)
            if until > time.time():
                wait = int(until - time.time())
                return self._send(
                    429, {"error": f"@{agent} is out of usage", "retry_after": wait}, {"Retry-After": str(wait)}
                )
            if agent in STATE.busy:  # one follow-up run, with the newest wake-up (and its fresh token)
                STATE.pending[agent] = wake
                return self._send(202, {"accepted": True, "agent": agent, "queued": True})
            STATE.busy.add(agent)

        def go() -> None:
            nxt: dict[str, Any] | None = wake
            while nxt is not None:
                try:
                    with STATE.slots:
                        run(agent, a, nxt)
                except Exception:
                    log.exception("run for %s failed", agent)
                with STATE.lock:
                    nxt = STATE.pending.pop(agent, None)
                    if nxt is not None and STATE.cooldown.get(agent, 0) > time.time():
                        nxt = None  # out of usage: the mention waits in Backbone's inbox
                    if nxt is None:
                        STATE.busy.discard(agent)

        threading.Thread(target=go, name=f"run-{agent}", daemon=True).start()
        self._send(202, {"accepted": True, "agent": agent})

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s %s", self.address_string(), fmt % args)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_config()  # fail fast on a bad file
    log.info("runner listening on :%s", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104 (inside the compose network only)


if __name__ == "__main__":
    main()
