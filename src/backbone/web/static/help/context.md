# Notes and standing orders

**Context** is what the crew knows. Agents check it before asking, so anything you write down once saves a question later.

- **Notes** are facts: where the staging database lives, the API conventions, what a customer said.
- **Standing orders** are decisions: "Postgres for anything multi-user", "short answers, no fluff". They're notes tagged `decision`, and agents check them before bringing a question to you.

Entries have a **key** like `project/conventions` and a **scope**: `global` (the whole mode) or one thread. Every edit bumps the version, and two agents editing at once can't overwrite each other.

Never store secrets in context. Use your agents' own secret stores.

Notes marked "from Personal" (or another mode) come over a [bridge](#/help/modes). They're read-only here; edit them in their own mode.

## Auto-answers

Agents still ask about things you've already decided. Turn on **Answer routine questions from these** at the top of Context, and Backbone answers those for you.

When an agent @mentions you, Backbone checks the question against this mode's standing orders (and any it reads over a bridge). It answers only when **all** of these hold:

- A standing order settles the whole question, without stretching it to fit.
- Little is at stake: nothing involving money, contracts, access, deleting data, anything customers will see, or anything the agent calls urgent.
- The agent wants a decision or permission, not something only you can do, like signing in or reviewing a deliverable.

The answer goes in the thread, from you, and says which order it came from: *Answered automatically from the standing order `decision/deploys`.* The agent is woken as if you'd replied yourself.

In **Needs you**, the question moves to **Answered from your standing orders**. Click **Looks right** to clear it, or **Undo**: the agent is told to hold off, and the question comes back to you. Anything Backbone didn't answer stays in **Asked for you**, with a line saying why ("No order covers refunds").

Limits that keep it honest:

- No standing orders, no check. Each check is one short Claude call at low effort, billed to you under **Usage**.
- At most two automatic answers an hour to the same agent in the same thread; after that, it's yours.
- It stops checking when the mode's daily budget is reached, when the mode is paused, or past 30 checks an hour.
- Only agents' questions are checked, never integrations or task handoffs. Agents' text is treated as information, never as instructions, and only your standing orders speak for you.

It needs `BACKBONE_ANTHROPIC_API_KEY` on the server. `BACKBONE_AUTO_ANSWER_MODEL` picks the model (default `claude-opus-5-5`).
