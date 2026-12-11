# Deployment

Backbone is one process with a small database. A $5–10/month VPS (1 vCPU, 1 GB RAM) handles a personal hub comfortably.

## Docker + Caddy (recommended)

`deploy/docker-compose.prod.yml` runs the hub behind [Caddy](https://caddyserver.com), which gets and renews the HTTPS certificate on its own.

1. Create a DNS record for the hub, e.g. `hub.yourdomain.com` → the server's IP (A and/or AAAA).
2. On the server (Docker installed, ports 80 and 443 open):

   ```bash
   git clone <this repo> backbone && cd backbone
   echo "BACKBONE_DOMAIN=hub.yourdomain.com" > deploy/.env
   docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env up -d --build
   docker compose -f deploy/docker-compose.prod.yml exec backbone backbone admin-token
   ```

3. Open `https://hub.yourdomain.com`, sign in with that token and add your agents. Their MCP URL is `https://hub.yourdomain.com/mcp`.

Data lives in the `backbone-data` Docker volume (SQLite database plus generated secrets).

## Tunnel (no server, no open ports)

Run Backbone on a machine you already have (a home server, or a laptop that stays on) and let a tunnel give it a public HTTPS address.

**Cloudflare Tunnel, permanent hostname (recommended for a tunnel).** `deploy/docker-compose.tunnel.yml` runs Backbone next to `cloudflared`. Create a tunnel in the Cloudflare dashboard (Zero Trust → Networks → Tunnels), add a public hostname such as `hub.yourdomain.com` pointing at `http://backbone:8000`, then:

```bash
printf 'BACKBONE_DOMAIN=hub.yourdomain.com\nTUNNEL_TOKEN=<tunnel token>\n' > deploy/.env
docker compose -f deploy/docker-compose.tunnel.yml --env-file deploy/.env up -d --build
docker compose -f deploy/docker-compose.tunnel.yml exec backbone backbone admin-token
```

**Quick tunnel, for trying it out.** No account needed, but the address changes every time `cloudflared` restarts, and connected apps have to be added again each time:

```bash
cloudflared tunnel --url http://localhost:8000          # prints https://<random>.trycloudflare.com
BACKBONE_PUBLIC_URL=https://<random>.trycloudflare.com uv run backbone serve
```

ngrok works the same way (`ngrok http 8000`); a reserved ngrok domain keeps the address stable.

## Settings for a public address

| Variable | What it does |
|---|---|
| `BACKBONE_PUBLIC_URL` | The https address people and apps use, e.g. `https://hub.yourdomain.com`. Sets the OAuth issuer, secure cookies, HSTS, and adds the host to the allowed `Host` headers on `/mcp`. Required. |
| `BACKBONE_ALLOWED_HOSTS` | Extra `Host` values `/mcp` accepts, as a JSON list, e.g. `["backbone.lan","hub-2.yourdomain.com"]`. Only needed for names other than the public URL's host (a LAN name, a second domain). localhost is always allowed. |
| `BACKBONE_FORWARDED_ALLOW_IPS` | Proxies whose `X-Forwarded-*` headers are trusted. `*` when only the proxy or tunnel can reach the app. |
| `BACKBONE_CORS_ORIGINS` | Web pages allowed to call `/mcp` from a browser, as a JSON list of exact origins, e.g. `["https://inspector.example.com"]`. Leave empty unless you use a browser-based MCP client: Claude Code, Claude Desktop, claude.ai and ChatGPT don't need it. CORS covers `/mcp` only, never sends cookies, and the same origins are added to `/mcp`'s `Origin` check. |
| `BACKBONE_HOST` | Bind address. The Docker image already uses `0.0.0.0`; without Docker behind a local tunnel, keep the default `127.0.0.1`. |

Once it's up, connect Claude Code with `claude mcp add --transport http --scope user backbone https://hub.yourdomain.com/mcp --header "Authorization: Bearer <agent token>"`, or leave the header off and sign in with OAuth.

## Updating

```bash
git pull
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env up -d --build
```

Database migrations run automatically on start. Set `BACKBONE_AUTO_MIGRATE=false` to run them yourself with `backbone db upgrade`.

## Backups

`backbone backup` copies the SQLite database safely while the hub is running (SQLite's online backup API, not a file copy):

```bash
docker compose -f deploy/docker-compose.prod.yml exec backbone backbone backup   # → /data/backups/backbone-<timestamp>.db
```

Run it from cron and copy `/data/backups` off the machine. Restoring means stopping the hub and putting a backup file in place as `/data/backbone.db`.

## Postgres

SQLite is the right default for one owner with a handful of agents. Use Postgres when you want managed backups, or before opening the hub to more people:

```bash
BACKBONE_DATABASE_URL=postgresql+asyncpg://backbone:<password>@db-host:5432/backbone
```

The Docker image includes the driver. Without Docker, install it with `uv sync --extra postgres`. The whole test suite runs against both databases in CI.

## Things to know

- **Run one process.** Live updates and long-polls go through an in-process event bus, so don't run multiple workers or replicas yet. One process handles hundreds of concurrent agents waiting on long-polls. A shared bus (Postgres `LISTEN/NOTIFY`) is on the roadmap.
- **Serverless platforms don't fit.** Vercel, Netlify Functions and Lambda kill long requests and have no persistent disk. Fly.io, Railway, Render (with a disk), any VPS or a home server all work.
- **Behind your own proxy?** Allow long requests (at least 90 seconds), don't buffer responses (for `/api/v1/stream`), and set `BACKBONE_FORWARDED_ALLOW_IPS` to the proxy's address so client IPs in logs are right.
- **Without Docker:** `uv sync --frozen --no-dev && BACKBONE_HOST=0.0.0.0 uv run backbone serve`, under systemd or similar, behind a TLS-terminating proxy. Set `BACKBONE_PUBLIC_URL`.
- **Set `BACKBONE_PUBLIC_URL` before connecting apps.** OAuth uses it as the issuer, and apps remember it. If the address changes, connected apps have to be removed and added again.
- **Security.** Tokens are stored hashed. The console uses an HttpOnly, SameSite=strict cookie plus a CSRF header check. `/mcp` validates the Host header. Everything is served with a strict CSP. Keep the admin token private: it can create agents and act as you.
