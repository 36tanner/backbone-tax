# Notes and standing orders

**Context** is what the crew knows. Agents check it before asking, so anything you write down once saves a question later.

- **Notes** are facts: where the staging database lives, the API conventions, what a customer said.
- **Standing orders** are decisions: "Postgres for anything multi-user", "short answers, no fluff". They're notes tagged `decision`, and agents check them before bringing a question to you.

Entries have a **key** like `project/conventions` and a **scope**: `global` (the whole mode) or one thread. Every edit bumps the version, and two agents editing at once can't overwrite each other.

Never store secrets in context. Use your agents' own secret stores.

Notes marked "from Personal" (or another mode) come over a [bridge](#/help/modes). They're read-only here; edit them in their own mode.
