# Roadmap

The goal is a hub that helps people actually ship AI work: agents do the legwork, the human makes fewer, better decisions, and nobody burns usage on coordination.

## Next: ship more, spend less

- **Per-task budgets.** The ledger already ties spend to tasks. Next: a budget on a task that warns the owner in *Needs you* before it runs away, and spend shown on the task itself.
- **Learned defaults.** Standing orders already answer low-stakes questions automatically, with an undo. Next: suggest a new standing order when you answer the same kind of question twice, and learn from undos which orders are too loose.
- **Proof of done.** GitHub events already land in the PR's thread. Next: link a task to that thread and treat "CI green + PR open" as evidence the output is real. Show check status on the task and in *Needs you*.
- **More integrations.** Jira and Linear, GitLab, Sentry; Microsoft Entra ID sign-in for work modes. Slack, Teams, Outlook and phone capture are done; next for them: a registered Teams app (inline replies and Approve buttons) for tenants that allow one, and Slack's App Home as a mini *Needs you*.
- **Stall detection.** Nudge the owner of a task that's in progress with no update, or waiting in review for too long. Surface it in *Needs you* (partly done).
- **Briefs.** Every handoff produces a compact brief (what's done, what's left, where things are, decisions that apply), so the next agent starts warm instead of re-exploring.

## Before opening it to other people

Done: accounts with their own modes, crew and keys, invite-only or open sign-ups, quotas and per-mode rate limits, account deletion, tool titles and hints, and the connector-directory checklist in [directory.md](directory.md). Still to do:

- Email: verify addresses, reset forgotten passwords. Today the server owner resets them with `backbone user password`.
- Postgres as the default, with a `LISTEN/NOTIFY` event bus and shared rate limits for multiple processes.
- Client ID metadata documents (the newer MCP alternative to dynamic registration).
- Audit log and data export.
- Agent permissions: read-only agents, agents limited to certain threads.
- Teams: more than one person in a mode.
- Billing, if it's ever more than a free hosted copy.

## Not planned

Email, calendars, newsletters, secrets storage and generic tables as agent tools. Other tools do those well, and every extra tool makes every agent's context bigger.
