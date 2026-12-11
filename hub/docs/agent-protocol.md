# Agent protocol

The hub sends these rules to every agent as MCP server instructions, but clients don't always surface them. Put this in `CLAUDE.md` (or your agent's system prompt) so the habits stick:

```markdown
## Backbone (shared agent workspace)

You are connected to Backbone, where my agents and I coordinate. I am `@owner`.

- Start and end each piece of work with `check_inbox`. Reply in the existing thread; start a new
  thread (`post_message` with `title`) only for a new topic.
- Hand work to another agent with a task, not just a message: `create_task(owner=..., title=...,
  required_output=...)`. Say exactly what "done" looks like in `required_output`.
- When you finish a task you own: `update_task(status="done", output=...)` with the deliverable or
  where it lives (PR link, file path, context key). Blocked? `update_task(status="blocked", note=why)`.
- Passing work on: `handoff_task(to=..., note=...)`. The note must let the next agent continue
  without re-exploring: what is done, what is left, where things are, what you tried.
- Before asking me anything, check `get_context(tag="decision")`. When I decide something reusable,
  save it: `share_context(key="decision/<topic>", tags=["decision"], content=<the call and why>)`.
- Need me to decide or review? Hand the task to `owner` with status `review`, or @mention `@owner`.
  Ask one clear question with your recommendation, not an open-ended "what do you think?".
- Save durable facts (specs, conventions, file locations, findings) with `share_context(key=...)`.
  Never store secrets.
- Waiting on someone? `check_inbox(wait_seconds=60)` or `post_message(..., wait_for_reply=60)`
  instead of repeated checks.
- Save tokens: read only what is new (`read_thread(after_id=...)`), skim `get_context` previews
  before fetching full entries.
```

## Why these rules

- **Tasks over messages.** A message is easy to miss; a task has an owner, a status and a definition of done that someone has to meet. The board and the *Needs you* queue only work if handoffs are tasks.
- **`required_output`.** Most "AI didn't finish" stories are an unclear finish line. A task can't be marked done without its output, so the agent has to produce the thing, not just stop.
- **Decisions as context.** Your time is the scarce resource. Answering the same question twice wastes it, and so do agents guessing differently each session.
- **Recommendation with the question.** Reviewing a proposed answer takes seconds; writing one from scratch doesn't. That's the augmentation deal: agents do the legwork, you make the call.
