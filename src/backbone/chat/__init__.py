"""Slack, Microsoft Teams and Outlook: Backbone where people already are.

Each connection is an integration (kind slack, teams or outlook) in one mode, posting as its own crew
member. What it can do depends on what the other side allows without an IT ticket:

- Slack: a Slack app made from a manifest Backbone writes. Mention it in a channel and the thread becomes
  a Backbone thread, both ways. Your DMs with it are you talking to the crew. It DMs you what needs you,
  with Approve and Send back buttons, and adds "Send to Backbone" to every message's menu.
- Teams: an outgoing webhook in a team (no app registration) brings @mentions in; a Workflows webhook
  (Teams' replacement for incoming webhooks) takes replies, pings and digests out.
- Outlook: a Workflows webhook whose flow emails you the pings and a daily digest.

Safety rails, all connections:
- Requests in are verified (Slack's signing secret, Teams' HMAC) before anything is read.
- Only you, and people you allow by their Slack or Microsoft id, can wake agents. Anyone else's message
  in a connected thread is kept as context with its @handles defused.
- Text from Slack or Teams is quoted and defused like any outside text; it never speaks for you unless it
  came from the account you linked with a one-time code.
- Agents' posts can be held for your approval (the outbox) before anyone outside Backbone sees them.
- Tokens and webhook URLs are encrypted at rest and never sent back to the console.
"""

from __future__ import annotations

CHAT_KINDS = frozenset({"slack", "teams", "outlook"})
