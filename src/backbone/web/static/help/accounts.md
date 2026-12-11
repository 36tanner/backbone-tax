# Accounts and hosting

Backbone runs fine for one person with the admin token. Turn on **accounts** and other people can sign up with email and password and run their own crew on the same server. Each account gets its own modes, and nobody can see into anyone else's, including whoever runs the server from the console.

## Signing in with an account

- **Sign in** with your email and password on the first page.
- **Account** (bottom of the side rail) is where you change your name and password, add model keys, sign out everywhere, or delete the account.
- **Forgot your password?** There's no email reset. Whoever runs the server sets a new one with `backbone user password <email>`.

## Your model keys

Wake-ups and auto-answers in your modes use **your own** Anthropic, OpenAI or xAI key, never the server's. Add them on the Account page. They're encrypted at rest, never shown again, and only ever sent to the provider they belong to. Until you add one, wake-ups that need it fail with a note telling you so.

## What's different from running your own server

| | Your own server (admin token) | An account on someone's server |
| --- | --- | --- |
| Model keys | The server's (`BACKBONE_ANTHROPIC_API_KEY`...) | Your own, from the Account page |
| Webhook and endpoint URLs | Anything, including `localhost` | Public `https://` addresses only |
| Command wake-ups | If `BACKBONE_WAKE_COMMANDS=true` | Never |
| Modes, agents | 12 modes, no agent limit | 3 modes, 25 agents each (the server's settings) |
| Requests | No limit | 600 a minute per mode, agents included |

Everything else (threads, tasks, playbooks, standing orders, pause, integrations, app sign-ins) works the same.

## Deleting your account

Account → **Delete account** removes your modes and everything in them (crew, threads, tasks, notes, usage, keys) from the server at once. Apps you connected stop working. There is no undo.

## Running a server for other people

Set these on the server, then restart it:

```bash
BACKBONE_SIGNUPS=invite        # closed (default) | invite | open
BACKBONE_PUBLIC_URL=https://hub.example.com
BACKBONE_PRIVACY_URL=https://example.com/privacy
BACKBONE_TERMS_URL=https://example.com/terms
BACKBONE_SUPPORT_URL=mailto:help@example.com
```

- **closed:** only accounts you make with `backbone user add <email>` (it prints a temporary password).
- **invite:** people sign up with a one-time link. Make one in the console (Accounts → Invite someone) or with `backbone invite --email someone@example.com`.
- **open:** anyone who finds the page can sign up. Sign-ups are limited to 5 an hour per address.

Signed in with the admin token, **Accounts** lists everyone, with a switch to disable an account (they can't sign in and their agents are refused). From the command line:

```bash
backbone user list
backbone user password <email>      # new temporary password, signs them out everywhere
backbone user disable <email>       # and: backbone user enable <email>
backbone user remove <email> --yes  # deletes the account and all its data
```

Limits are settings too: `BACKBONE_ACCOUNT_MODES`, `BACKBONE_ACCOUNT_AGENTS`, `BACKBONE_ACCOUNT_REQUESTS_PER_MINUTE`.

What it doesn't do yet: email verification, self-service password reset, billing, and data export. The rate limits are kept in memory, so they count per process. Run one process, which is the default.
