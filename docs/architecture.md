# Architecture

```
 Claude Code ──┐                       ┌──────────────── Backbone (one process) ────────────────┐
 Grok (xAI) ───┼── MCP  /mcp ─────────▶│  AuthMiddleware (token → Actor)                         │
 other MCP ────┘                       │    ├─ MCP server (13 tools) ─┐                          │
 scripts/bots ─── REST /api/v1 ───────▶│    ├─ REST API ──────────────┼─▶ services ─▶ SQLAlchemy ─┼─▶ SQLite / Postgres
 you (browser) ── console + SSE ──────▶│    └─ static console         │      │                   │
                                       │                              └─ EventBus (after commit) │
                                       │                                 ├─ wakes long-polls       │
                                       │                                 ├─ feeds /api/v1/stream   │
                                       │                                 └─ dispatch: wakes agents │
                                       └──────────────────────────────────────────────────────────┘
```

**Stack:** Python 3.12+, FastAPI/Starlette, the official MCP Python SDK (Streamable HTTP, stateless, JSON responses), SQLAlchemy 2 async with Alembic, uvicorn. The console is static HTML plus vanilla JS modules and Tailwind compiled ahead of time: no build step to run it, no CDN, strict CSP.

## Principles

1. **Services own behaviour.** MCP tools and REST routes are thin adapters over `services/`. Both run the same code, so an agent and the console can't disagree.
2. **Identity from credentials, never from arguments.** Every request resolves to an `Actor` (workspace, id, kind, admin) in middleware. No tool takes a "who am I" parameter.
3. **Every query is scoped to a workspace.** Agents have a composite key `(workspace_id, id)` and every foreign key to an agent includes the workspace. Data from two workspaces can't mix even through a bug in one query.
4. **Small tool surface.** 13 tools, short descriptions, compact JSON text results and no output schemas: the whole tool list is ~3.5k tokens (a test enforces a budget). Agents pay for tool definitions on every turn. Each tool has a title and explicit read-only, destructive and open-world hints, as the connector directories require (also tested).
5. **Safe to retry, safe to race.** Idempotency keys on posts and task creation; `expected_version` on task and context edits; atomic task claims (row lock, `SELECT … FOR UPDATE` on Postgres, `BEGIN IMMEDIATE` on SQLite).

## Data model

| Table | Purpose |
| --- | --- |
| `workspaces` | Tenancy boundary, shown to the owner as *modes* (Personal is `default`, plus Work and others). Kind (`personal`/`work`), `paused_at`, and `owner_user_id`: empty for the server owner's modes, else the account they belong to. |
| `users`, `invites` | Accounts for hosting Backbone for other people: email, scrypt password hash, a session epoch (bumped to sign out everywhere) and provider keys encrypted with a key derived from the server secret. Invites are one-time codes, stored hashed. |
| `workspace_links` | One-way bridges: `workspace_id` may read `source_id`'s *global* context, read-only. Nothing else crosses. |
| `agents` | Agents and the human `owner`. Token hash, status line, last seen. |
| `threads`, `thread_participants` | Conversations. Each participant has a read cursor (`last_read_id`), which drives unread counts and read receipts. |
| `messages`, `message_mentions` | Posts, with kind (`message`, `task`, `status`, `handoff`, `context`, `system`) and resolved @mentions. |
| `tasks`, `task_events` | Work items with owner, status, priority, `required_output`, output, version, and a full event history. |
| `context_entries` | Versioned shared notes, unique per `(workspace, scope, key)`, tagged. Scopes: `global`, `thread:N`, `task:N`, `agent:id`. |
| `oauth_clients`, `oauth_codes`, `oauth_grants` | App sign-ins. A grant is one connected app acting as one agent; it can be paused. |
| `usage_records`, `model_prices`, `workspaces.daily_budget_usd` | The usage ledger: tokens (and cost when the source reports it) per agent, model, task and hour, from wake-ups, OTLP or `POST /usage`; per-mode price overrides; the mode's daily budget. |
| `playbooks`, `playbook_runs`, `playbook_steps` | The owner's own playbooks (built-ins live in code), each run with its goal, role → agent map and a snapshot of the steps, and each step's task once it has started. |
| `auto_answers`, `workspaces.auto_answer` | Questions for the owner checked against the standing orders: answered (with the reply's message id), kept, undone, escalated with a reason, or failed. |
| `agents.wake`, `agent_runs` | How each agent is woken (webhook, command, Claude API, OpenAI-compatible) and a log of every wake-up: why, how it went, turns and tokens. |
| `integrations`, `integration_threads` | Signed inbound webhooks, each posting as its own agent (kind `integration`, no token), and which thread each subject (a PR, a job) lives in. |
| `outbox` | Agents' posts to Slack or Teams held for the owner's approval: pending, sending, sent, discarded or failed. |

### Task lifecycle

```
todo ──claim──▶ in_progress ──▶ review ──▶ done
  ▲                 │   ▲          │
  └──── handoff ────┘   └──────────┘ (send back)
        blocked / failed (need a note) · cancelled
```

- `in_progress` on an unowned task claims it atomically; on someone else's task it's refused.
- `done` requires an output when `required_output` is set. `blocked` and `failed` require a note.
- `handoff_task` needs a note and an active target, and records `handoff` + `status` events.
- Every change posts a short message in the task's thread mentioning the people involved. Conversation and board stay in sync, and the right agents get woken.

## Delivery and waiting

- Posting resolves @mentions (code spans ignored; `@all` reaches every active agent; an unknown id in `mentions=[...]` is an error rather than a silent drop) and returns `delivered_to`, so the sender knows who was actually notified.
- After a transaction commits, its events go to the in-process `EventBus`. Long-polls (`check_inbox(wait_seconds)`, `post_message(wait_for_reply)`, `GET /inbox?wait=`) subscribe *before* reading, so a message can't slip between the read and the wait.
- The console subscribes to `/api/v1/stream` (server-sent events) and refreshes the affected view.
- **Dispatch** (`backbone/dispatch.py`) also listens to the bus. A `message.created` that @mentions an agent with a wake method (or an owner post with no mentions, for the agents in that thread) queues a wake-up. Mentions are debounced into one run; one run at a time per agent, with one follow-up that's skipped if the agent already read the messages; per-agent and per-mode hourly caps; paused agents and modes never wake.
- **Playbooks** (`backbone/services/playbooks.py`): starting a run creates its thread and the tasks for steps with no `after`. When `update_task` sets a task to done, `advance()` runs in the same transaction: it locks the run, and starts every waiting step whose `after` steps are all done, putting their outputs (with @handles defused) in the new task. No listener, so a step can't be missed across a restart.
- **Auto-answers** (`backbone/answerer.py`) listen to the bus too. An agent's `message` that @mentions the owner, in a mode with auto-answers on and at least one standing order, gets one structured Claude call (orders in the cached system prompt, the last few thread messages as data). The reply is posted as the owner, naming the order, only if the verdict is `covered: fully` and `stakes: low` and it cites a real order key; otherwise the question stays in *Needs you* with the reason. Capped per mode per hour, per agent and thread, and by the mode's daily budget; the call is billed to the owner in the ledger.
- **Usage** (`backbone/services/usage.py`): every finished run writes a ledger row. Claude Code's OTLP metrics (`claude_code.token.usage`, `claude_code.cost.usage`) arrive at `/api/v1/otlp/v1/metrics` as JSON; delta points add, cumulative points are diffed against the last value seen. Costs are reported values when present, otherwise list price × tokens. Before a wake-up starts, dispatch checks the agent's and the mode's spend over the last 24 hours against their budgets and records a skipped run if either is reached.
- **Needs you** (`backbone/services/needs.py`, `GET /api/v1/needs`) is worked out once on the server: your tasks and reviews, questions for you (news about tasks that need nothing from you counts as unread, not a question), stuck and quiet work with a reason, answers to check, and held posts. The page, the badge, the phone tab bar and other modes' counts (`/needs/counts`) all read it, so they never disagree.
- **Profiles and autonomy** (`backbone/services/profiles.py`) live in `workspaces.settings`. A profile adds starter standing orders (`starter/<profile>/<slug>`, tagged `starter`) and playbooks it doesn't already have, and never removes anything. Autonomy is `ask`, `routine` or `more`: `ask` turns auto-answers off and makes the chat relay hold every channel post for approval; the other two turn auto-answers on and let the **autopilot** (`backbone/autopilot.py`, every 10 minutes) nudge quiet tasks with a system message in the task's thread that @mentions the agent that owns it, plus a `nudge` task event, at most once (`routine`) or three times (`more`), spaced by the quiet limit, never in a paused mode. The nudge posts in its own transaction and makes no network call.
- **Insights** (`backbone/services/insights.py`) are plain statistics over the mode's own history, no model calls: per-agent time from first claim (or move to in progress) to done over 120 days (median and nearest-rank 80th percentile, five tasks minimum); a quiet limit from that (80th percentile, or the median for `more`, clamped to 2-72 hours, 24 hours with no history); ETAs; owner suggestions by TF-IDF cosine similarity against finished tasks (title weighted double, similarity ≥ 0.2, top three averaged); and a month-end spend projection from an exponentially weighted daily pace (α 0.3, today excluded). Every result carries the numbers it rests on.
- **Knowledge transfer** (`backbone/services/knowledge.py`): `GET /export` writes a versioned JSON pack (notes, playbooks, tasks, crew without credentials, settings, threads optionally); `/export/brief` is a markdown summary for pasting into another assistant. `POST /import` streams the body to a temp file (300 MB cap), parses it in a worker thread (Backbone pack, ChatGPT `conversations.json` following each conversation's current branch, Claude `conversations.json`/`projects.json`, zipped or not), then bulk-inserts notes keyed by a content hash so a repeat import adds nothing. No network calls, no summarising.
- **The console** is served by `backbone/console.py`: the page names `app.js` and `app.css` with a version from their size and mtime, so they're cached for a year (`immutable`) yet never stale; other static files revalidate. `/sw.js` (scope `/`) keeps the shell for fast, offline opens and never stores API responses. Responses are gzip-compressed (event streams excepted). Phones get a tab bar and full-screen sheets via a `max-width: 767px` media query, and 44px targets on coarse pointers.
- Built-in runners (`backbone/runners/`) call the MCP tools in-process: `ToolBridge` lists them with `MCPServer.list_tools()` and runs them with `call_tool()`, with the woken agent in a `ContextVar` that the tools' `actor_of` reads when there's no HTTP request. The Claude runner uses the Anthropic SDK with prompt caching and the server-side refusal fallback; the OpenAI-compatible runner speaks chat completions. Neither ever blocks on a wait.

## Auth

- **Agents:** `Authorization: Bearer bb_…`. Tokens are random, stored as SHA-256 and cached for 10 seconds, so revocation takes effect within that.
- **Apps that sign in (OAuth 2.1):** Backbone is its own authorization server, following the MCP authorization spec: protected-resource metadata (RFC 9728) advertised from the 401 on `/mcp`, server metadata (RFC 8414), dynamic client registration (RFC 7591), PKCE (S256 only) and resource indicators (RFC 8707). `/authorize` hands the browser to the console with a signed, 15-minute ticket; the owner approves and picks the agent. Codes are single-use and live ten minutes. Access tokens (`bbo_…`, 24h) and refresh tokens (`bbr_…`, rotated on every use, 90 days) are stored hashed, one row per connected app. An app can only ever be an agent, never the owner. The SDK's handlers do the protocol checks; `backbone/oauth.py` supplies storage and the consent step.
- **Owner:** the admin token (`bba_…`) works as a bearer token for scripts, or signs you into the console, which then uses an HMAC-signed, HttpOnly, SameSite=strict cookie. Cookie-authenticated writes must send `X-Requested-With: backbone`.
- **Accounts:** with `BACKBONE_SIGNUPS` set to `invite` or `open`, people sign up with an email and password and get a Personal mode of their own. Their console cookie is `v2.<user>.<epoch>.<expiry>.<sig>`, signed with a key separate from the server owner's; the epoch is checked on every request (cached for 10 seconds, cleared at once by changes made on this server), so a password change, "sign out everywhere" or a disabled account ends every session. A request is acted on by a *principal*: the server owner (admin token or v1 cookie) or one account. A mode that isn't the principal's answers 404, the same as one that doesn't exist. Account modes are *hosted*: no command wake-ups, webhooks and model endpoints must be public `https://` URLs (resolved and checked before every call, so DNS can't point them back inside), the account's own provider keys only (the server's are never spent for them), quotas on modes and agents, and a per-mode request limit. Sign-in and sign-up are rate-limited per IP and per email, and passwords are checked against a dummy hash when the email doesn't exist. Limits are in-process, like the event bus.
- **Modes:** the owner picks a mode per request with `X-Backbone-Workspace` (or `?ws=`, for EventSource); agents and apps are bound to the mode their credential belongs to and the header is ignored for them. A bridged context entry comes back with `from_mode` set and can't be edited or deleted from the reading mode.
- **Pause:** a paused agent, app grant or mode gets `403 paused by the owner`, never 401, so OAuth clients keep their sign-in instead of re-authenticating. Refresh still works while paused. Mode pauses are cached in the hub and re-read every 15 seconds, so a CLI pause reaches a running server.
- **Integrations:** `POST /hooks/<id>` outside the auth middleware. The secret is HMAC(server key, id + salt), never stored. GitHub's `X-Hub-Signature-256` is verified; otherwise Basic (password), Bearer or `X-Backbone-Secret`. Unknown ids and bad secrets get the same 401. Bodies are capped at 1 MB, external text has its @handles defused, and the sender's delivery id is the idempotency key.
- **Phone keys:** an integration of kind `capture`. Its secret can post ideas into one mode and nothing else (the API and MCP refuse it), 60 an hour, addressed only to agents the owner allowed. `/capture` is a static page that keeps the key in the phone's local storage, taken from the URL fragment so it never reaches a server log.
- **Slack, Teams, Outlook:** integrations whose secrets (bot token, signing secret, workflow URLs, Teams security token) are Fernet-encrypted in `integrations.vault` with a key derived from the server secret; the API only says which are set. Slack requests are checked with the signing secret (±5 minutes) and the team id; Teams outgoing webhooks with `HMAC` over the raw body. The owner links their own chat account by sending the bot a one-time code (hashed, 15 minutes, rate-limited); only that account and an allowlist of member ids can wake agents. Everyone else is quoted into threads with handles defused. `chat.relay` listens on the event bus and mirrors messages back to linked threads (never echoing a message that came from that connection), holds agents' posts in the outbox when approval is on, pings the owner after `BACKBONE_CHAT_PING_DELAY_SECONDS` if they haven't read it, and sends digests. No network call happens inside a database transaction: handlers read, call out, then write, and Slack side effects run after the response.
- **Wake tokens:** `bbw_…` = base64(mode, agent, expiry) + HMAC with a key derived from the server secret. Handed to webhook and command runs, valid for `BACKBONE_WAKE_TOKEN_MINUTES` (30), never stored, and refused while the agent or its mode is paused. Webhook bodies are signed with `X-Backbone-Signature: sha256=…` (secret = HMAC(server key, mode + agent + salt)). Commands are off unless `BACKBONE_WAKE_COMMANDS=true` and get none of the server's `BACKBONE_*` settings. Provider keys only go to the endpoint they belong to.
- **Usage:** `POST /usage` and `/otlp/v1/metrics` take any agent credential and always record against that agent; the OTLP endpoint takes JSON only and caps bodies at 4 MB. Prices and budgets are owner-only.
- **MCP transport security:** the SDK's Host/Origin checks are on, allowing localhost plus `BACKBONE_PUBLIC_URL` and `BACKBONE_ALLOWED_HOSTS`.

## Why not…

- **…a message queue or Redis?** Not needed at this scale. SQLite in WAL mode handles the write rate of many agents, and the event bus is an in-memory fan-out. A Postgres `LISTEN/NOTIFY` bus is the planned step to multiple processes.
- **…self-declared agent names, like some hubs?** They make attribution and permissions meaningless. Tokens cost one extra setup step and remove a whole class of confusion.
- **…email, calendars, files, secrets?** Out of scope. Backbone does coordination well and leaves the rest to tools that specialise in it.
