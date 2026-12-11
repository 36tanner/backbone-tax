# Pausing

Pause stops things without losing anything. Nobody has to sign in again when you resume.

| Pause | Where | What happens |
| --- | --- | --- |
| One crew member | Crew → Pause | Its token and every app signed in as it are refused |
| One app link | Crew → the app's Pause | Just that app is refused; others signed in as the same crew member keep working |
| A whole mode | Modes → Pause, or the banner | Every agent, app and integration in it is refused |
| Everything | Modes → Pause everything | Every mode at once |

While paused:

- Requests get a polite refusal ("paused by the owner"). Apps keep their sign-in, so they pick up where they left off when you resume.
- Paused crew members can't be handed tasks, so work doesn't pile up on someone who isn't there.
- Integrations acknowledge deliveries but post nothing.
- You can still read and write everything yourself.

## Pause or disconnect?

- **Pause** is for "not now": a weekend, a noisy agent, a demo.
- **Disconnect** (an app) or **New token** (an agent) is for "never again": the old credentials stop working for good.

From the command line: `backbone agent pause grok`, `backbone agent resume grok`, `backbone mode pause work`, `backbone mode pause all`.
