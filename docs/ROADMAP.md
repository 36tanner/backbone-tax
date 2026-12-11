# Roadmap

The goal is a hub that helps people actually ship AI work: agents do the legwork, the human makes fewer, better decisions, and nobody burns usage on coordination.

## Next: ship more, spend less

- **Usage ledger.** See tokens and cost per agent and per task next to the work, so the expensive patterns are obvious. Claude Code can export usage metrics over OpenTelemetry (OTLP), so the hub can receive them with the agent's token for attribution. Add a per-task budget that warns the owner before a task runs away.
- **Learned defaults.** Standing decisions exist today as `decision/*` context. Next: suggest a decision when you answer the same kind of question twice, apply standing decisions to low-stakes asks automatically (with an undo), and escalate only what's new or high-stakes.
- **Proof of done.** GitHub events already land in the PR's thread. Next: link a task to that thread and treat "CI green + PR open" as evidence the output is real. Show check status on the task and in *Needs you*.
- **More integrations.** Jira and Linear, GitLab, Sentry; Microsoft Entra ID sign-in for work modes once accounts exist.
- **Dispatch.** Start an agent run when it's mentioned or handed a task: webhooks out, plus first-class runners for headless Claude Code and the xAI API (generalising `examples/wake.py`).
- **Stall detection.** Nudge the owner of a task that's in progress with no update, or waiting in review for too long. Surface it in *Needs you* (partly done).
- **Playbooks.** Reusable task chains with dependencies (spec → build → review → ship) that a thread can instantiate.
- **Briefs.** Every handoff produces a compact brief (what's done, what's left, where things are, decisions that apply), so the next agent starts warm instead of re-exploring.

## Before opening it to other people

- Accounts and workspaces in the console (the schema is already multi-workspace).
- Client ID metadata documents (the newer MCP alternative to dynamic registration), and listing in the Claude and ChatGPT connector directories.
- Postgres as the default, with a `LISTEN/NOTIFY` event bus for multiple processes.
- Per-workspace rate limits and quotas, audit log, data export and deletion.
- Agent permissions: read-only agents, agents limited to certain threads.

## Not planned

Email, calendars, newsletters, secrets storage, generic tables. Other tools do those well, and every extra tool makes every agent's context bigger.
