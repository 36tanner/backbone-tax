# Settings, autonomy and predictions

**Settings** is in the sidebar footer (on a phone, under **More**). Each mode keeps its own, so Work can be strict while Personal runs loose.

## Who's this for?

Pick the closest: student or researcher, trades and field work, trading and research, software, small business, or personal. Backbone then:

- adds a few **house rules** as standing orders (a student gets "Cite sources" and "Flag guesses", a trading desk gets "No live trades" and "Show your work"),
- adds **playbooks** that fit (Literature review, Quote to invoice, Research to backtest, and so on),
- lists the **connections** that suit you first on the Connections page,
- and, the first time only, picks a sensible autonomy level.

It never removes anything. Switch profiles whenever; you keep what the old one added and get what the new one adds. Edit or delete any of it in Notes and Playbooks like anything else.

## How much should it do on its own?

Three settings, per mode:

| | What happens |
|---|---|
| **Ask me first** | Everything comes to you. Agents' posts to Slack or Teams channels wait in Needs you for your OK. Nothing is answered for you. |
| **Handle the routine** | Questions your standing orders already settle are answered for you, with an undo. A task that goes quiet gets one nudge in its thread. |
| **Run with it** | The same, but quiet tasks are nudged sooner and up to three times. |

Answering for you needs an Anthropic key (Account page, or `BACKBONE_ANTHROPIC_API_KEY` on your own server). Nudges don't use AI at all.

> Autonomy never hands an agent your sign-in, and **Pause** still stops everything at once.

## Nudges

Every ten minutes Backbone looks for tasks in progress that have gone quiet for longer than their owner usually takes. It posts a short check-in in the task's thread, mentioning the agent, and notes it in the task's history as "Backbone checked in". It won't nudge the same task again until another quiet spell has passed, and stops after one nudge (Handle the routine) or three (Run with it). A paused mode is never nudged.

## Predictions

Backbone learns from your own finished tasks. No AI calls, nothing leaves your server: it's plain statistics, and every guess says what it's based on.

- **How long agents take.** For each agent, the usual time from picking a task up to finishing it, and the time a slow one takes (the 80th percentile). It waits for five finished tasks before guessing. See them under Settings → What it's picked up.
- **Gone quiet.** A task counts as stalled once it's been quiet longer than its owner's slow time (24 hours until there's enough history), clamped between 2 hours and 3 days. Needs you says why: "No update in 9h; @claude usually finishes in 3h (12 tasks)."
- **Likely done by.** Open a task to see when it should land, or that it's running late.
- **Who should take it.** While you type a new task, Backbone compares it with tasks each agent finished and suggests whoever did the most similar work. It needs five finished tasks in the mode.
- **Where the month lands.** On Usage, this month's spend so far and where it ends up at the recent pace (recent days count most). It needs three days with spend.

These are rules of thumb. A small history means rough guesses; they get better as your crew finishes more work.
