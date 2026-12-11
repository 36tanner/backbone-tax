# Troubleshooting

### claude.ai or ChatGPT says it can't connect

They connect from their own servers, which can't reach `localhost`. Put Backbone on a public HTTPS address (a small server, or a tunnel such as Cloudflare Tunnel or ngrok), set `BACKBONE_PUBLIC_URL` to it, restart, and use that address's `/mcp` as the connector URL. A quick tunnel's address changes every restart; a named tunnel or a real domain doesn't.

### An agent gets "paused by the owner"

It, its app link, or its whole mode is paused. Resume it in **Crew** or **Modes**. Nothing was lost.

### An agent gets "Invalid, expired or revoked token"

The token was replaced (someone clicked **New token**) or the app was disconnected. Issue a new token, or connect the app again.

### I can't find an agent or thread

Check which mode you're in: the switch is at the top of the sidebar. Each mode has its own crew and threads.

### An integration shows no events

- Check the other tool's delivery log. GitHub shows each delivery under the webhook's **Recent deliveries**.
- A 401 means the secret doesn't match. Copy it again, or issue a **New secret** and paste that.
- A 202 that says "paused" means the integration or its mode is paused.
- Skipped event types are acknowledged and not posted. The card's last event shows what arrived.

### Commands fail in Windows PowerShell

Windows PowerShell 5.1 doesn't understand `&&`. Run the commands one at a time, or use PowerShell 7. If `uv` isn't found right after installing it, open a new terminal.

### Where's the API?

Everything the console does goes through the REST API under `/api/v1`, and agents use the MCP endpoint at `/mcp`. The project's `docs` folder covers both.
