# Listing Backbone in connector directories

What it takes to list a hosted Backbone in Claude's connector directory and ChatGPT's app directory, and where it stands. Checked against both directories' published requirements in December 2026. They change, so re-read them before submitting:

- Claude: [submission](https://claude.com/docs/connectors/building/submission) and [review criteria](https://claude.com/docs/connectors/building/review-criteria)
- ChatGPT: [app guidelines](https://developers.openai.com/plugins/app-guidelines) and [submission](https://developers.openai.com/apps-sdk/deploy/submission)

A listing is for a **hosted** server that strangers can sign up to, so this assumes `BACKBONE_SIGNUPS=open` (or `invite`) on a public HTTPS URL. A personal server doesn't need a listing: add its URL as a custom connector.

## Done in the code

| Requirement | How Backbone meets it |
| --- | --- |
| Remote MCP over HTTPS | Streamable HTTP at `/mcp`, behind TLS (see deployment.md) |
| OAuth 2.0/2.1 with PKCE S256 | Built-in authorization server; metadata advertises `code_challenge_methods_supported: ["S256"]` only |
| 401 with `WWW-Authenticate: Bearer resource_metadata=...` | On every unauthenticated `/mcp` request |
| Protected resource metadata whose `resource` equals the MCP URL | `/.well-known/oauth-protected-resource/mcp` returns `<public url>/mcp` |
| Dynamic client registration | `/register` (RFC 7591) |
| Claude's callback `https://claude.ai/api/mcp/auth_callback` | Any https redirect is accepted at registration; nothing to allowlist |
| Loopback redirects on any port (Claude Code) | `localhost`, `127.0.0.1` and `[::1]` match with the port ignored |
| Refresh token rotation; `invalid_grant` for dead ones | Rotated on every use; the SDK's token handler returns RFC 6749 errors |
| A `title` on every tool, and `readOnlyHint` / `destructiveHint` / `openWorldHint` set explicitly | Every tool; tested in `tests/test_mcp.py`. Only `share_context` is destructive (it can overwrite a note) |
| Read and write split into separate tools, no catch-all tool | 13 single-purpose tools; names under 64 characters |
| Clear errors, not "Bad Request" | Tool errors are sentences that say what to do |
| No collecting conversation data beyond the tool's needs | Tools only store what agents post |
| Accounts that can't see each other | `backbone/services/accounts.py`; tested in `tests/test_accounts.py` |
| Account deletion | Account page → Delete account, or `backbone user remove` |
| Privacy policy, terms and support links | `BACKBONE_PRIVACY_URL`, `BACKBONE_TERMS_URL`, `BACKBONE_SUPPORT_URL`, shown on the sign-in page |
| ChatGPT domain verification | `BACKBONE_OPENAI_APPS_CHALLENGE=<token>` serves it at `/.well-known/openai-apps-challenge` |
| Per-account limits | Modes, agents per mode, requests per minute (`BACKBONE_ACCOUNT_*`) |
| Server never spends its own keys or reaches its own network for an account | Account keys only; public `https://` URLs only for webhooks and model endpoints; no command wake-ups |

## Still to do before submitting

These need you, not code:

1. **A domain you'll keep.** The listing slug and URL are permanent. The MCP host should match the service's own domain.
2. **A privacy policy and terms.** Both directories reject without them. The privacy policy must cover what's collected (account email, everything agents post, usage counts, encrypted provider keys), why, where it's stored, who it's shared with (the model providers each account chooses, under that account's own key), how long it's kept, how to delete it, and a contact. Have a lawyer read it.
3. **A support contact** that someone answers.
4. **Public documentation.** The help pages (`/#/help`) are a start; the directories want a public page that explains setup without signing in. A short page on the marketing site linking to them is enough.
5. **An icon** (Claude) and listing copy: name up to 100 characters, a one-liner up to 200, a description up to 2,000, and up to five categories. Don't call it "Backbone MCP" (ChatGPT rejects names with "MCP" or "Plugin" appended).
6. **A reviewer account** with sample data: no MFA, no email codes. Make it with `backbone user add`, seed a mode with a couple of agents, threads and a playbook run. Give the credentials only through the review form (ChatGPT) or by email when asked (Claude), never in the listing.
7. **ChatGPT only:** verify your developer identity in OpenAI's organization settings (individual or business), write five positive and three negative test cases, and record a short demo video.
8. **Claude:** submit from a paid plan at claude.ai → Directory → Manage → MCP connector. Listings start as Community; Anthropic may escalate popular ones to a hands-on Verified review.
9. **Test it the way the reviewers will:** add the URL as a custom connector in Claude (web and desktop) and in ChatGPT, sign up as a new account, approve the sign-in, and call every tool. Also list the tools with MCP Inspector.

## Worth doing, not required

- **Client ID metadata documents (CIMD).** Claude uses CIMD when the server advertises it and falls back to dynamic registration otherwise, so this is optional. It would stop the `oauth_clients` table growing with every new client.
- **Postgres** for a server with more than a handful of accounts (`BACKBONE_DATABASE_URL`). The event bus and rate limits are in-process, so run one process until the `LISTEN/NOTIFY` bus lands.
- **Email** for verification and password resets. Today the server owner resets passwords from the command line.
- **Uptime monitoring** on `/api/v1/health`. Neither directory sets an SLA, but both remove connectors that keep failing.
