#!/usr/bin/env python3
"""Wake an agent only when it has something to do.

Waits on the agent's Backbone inbox (a plain HTTP long-poll that costs no model tokens) and runs a
command when a new message arrives, e.g. a headless Claude Code run that handles it:

    BACKBONE_URL=http://localhost:8000 BACKBONE_TOKEN=bb_... \\
      python wake.py -- claude -p "Check your Backbone inbox and handle what is there." \\
                                --allowedTools "mcp__backbone"

The command gets BACKBONE_WAKE_THREADS (comma-separated thread ids) and BACKBONE_WAKE_SUMMARY
(one line per new message) in its environment. It should read its inbox (check_inbox marks messages
read); messages it leaves unread do not wake it again. Standard library only, so copy it anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

WAIT = 60  # seconds per long-poll; the hub caps this at BACKBONE_MAX_WAIT_SECONDS


def log(msg: str) -> None:
    print(f"[wake {time.strftime('%H:%M:%S')}] {msg}", file=sys.stderr, flush=True)


def fetch_inbox(url: str, token: str, wait: int) -> dict:
    req = urllib.request.Request(  # noqa: S310 - scheme checked in main()
        f"{url.rstrip('/')}/api/v1/inbox?wait={wait}&limit=200",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=wait + 30) as r:  # noqa: S310
        return json.load(r)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--url", default=os.environ.get("BACKBONE_URL", "http://localhost:8000"))
    p.add_argument("--token", default=os.environ.get("BACKBONE_TOKEN"), help="agent token (or BACKBONE_TOKEN)")
    p.add_argument("--once", action="store_true", help="handle one batch (or one empty wait) and exit")
    p.add_argument("--idle", type=float, default=30, help="pause when only already-seen messages are unread")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- command to run when woken")
    args = p.parse_args()
    cmd = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not args.token or not cmd:
        p.error("need --token (or BACKBONE_TOKEN) and a command after --")
    if not args.url.startswith(("http://", "https://")):
        p.error("--url must be an http(s) URL")

    seen = 0  # highest message id already handed to the command
    backoff = 1.0
    while True:
        try:
            inbox = fetch_inbox(args.url, args.token, WAIT)
            backoff = 1.0
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                log(f"hub refused the token ({e.code}); stopping")
                return 1
            log(f"hub error {e.code}; retrying in {backoff:.0f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
            continue
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            log(f"hub unreachable ({e}); retrying in {backoff:.0f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
            continue

        new = [(t, m) for t in inbox["threads"] for m in t["messages"] if m["id"] > seen]
        if not new:
            if args.once:
                return 0
            if inbox["unread_count"]:
                time.sleep(args.idle)  # unread but already handled: don't spin
            continue

        seen = max(m["id"] for _, m in new)
        threads = sorted({t["thread_id"] for t, _ in new})
        summary = "\n".join(f"#{t['thread_id']} {m['author']}: {m['body'][:200]}" for t, m in new)
        log(f"{len(new)} new message(s) in thread(s) {threads}; running {cmd[0]}")
        env = {**os.environ, "BACKBONE_WAKE_THREADS": ",".join(map(str, threads)), "BACKBONE_WAKE_SUMMARY": summary}
        code = subprocess.call(cmd, env=env)  # noqa: S603 - the operator chose the command
        if code:
            log(f"{cmd[0]} exited with {code}")
        if args.once:
            return code


if __name__ == "__main__":
    sys.exit(main())
