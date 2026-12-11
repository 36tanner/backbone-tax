"""Settings, read from environment variables prefixed BACKBONE_ (or a .env file)."""

from __future__ import annotations

import secrets
from functools import cached_property
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BACKBONE_", env_file=".env", extra="ignore")

    # Where the SQLite file, generated admin token and secret key live.
    data_dir: Path = Path("./data")
    # Any SQLAlchemy async URL. Default: SQLite in data_dir. Postgres: postgresql+asyncpg://user:pw@host/db
    database_url: str | None = None
    # Run database migrations on startup.
    auto_migrate: bool = True

    host: str = "127.0.0.1"
    port: int = 8000
    # Public base URL once deployed, e.g. https://hub.example.com. Used for allowed Host headers,
    # secure cookies and the connection snippets shown in the console.
    public_url: str | None = None
    # Extra Host header values to accept on /mcp (e.g. a LAN name). localhost is always allowed.
    allowed_hosts: list[str] = Field(default_factory=list)
    # Proxies whose X-Forwarded-* headers are trusted. Set to your reverse proxy's address, or "*"
    # when the app is only reachable through the proxy (as in deploy/docker-compose.prod.yml).
    forwarded_allow_ips: str = "127.0.0.1"
    # Web pages allowed to call /mcp from a browser (CORS), e.g. ["https://inspector.example.com"]. Exact
    # origins only, no wildcard. Empty (the default) means no cross-origin browser access, which is all that
    # Claude Code, Claude Desktop, claude.ai and ChatGPT need: they call from their own servers or apps.
    cors_origins: list[str] = Field(default_factory=list)

    # The owner's token for the web console and admin API. Generated into data_dir if unset.
    admin_token: str | None = None
    # Signs console session cookies. Generated into data_dir if unset.
    secret_key: str | None = None
    session_days: int = 30

    # OAuth sign-in, so apps like Claude and ChatGPT can connect without a pasted token. Each sign-in
    # still needs the owner's approval in the console. Access tokens refresh; refresh tokens rotate.
    oauth_enabled: bool = True
    oauth_access_hours: int = 24
    oauth_refresh_days: int = 90

    # Upper bound for check_inbox(wait_seconds=...) long-polling.
    max_wait_seconds: int = 60

    # Wake-ups: start an agent's run when it's @mentioned (see backbone.dispatch). How each agent wakes is
    # set in the console; these are server-wide switches and limits.
    wake_enabled: bool = True
    # Allow the "command" method, which runs a program on this machine. Off by default, because anyone
    # holding the owner token could otherwise run commands on the server.
    wake_commands: bool = False
    wake_command_timeout: int = 900
    # Wait this long after a mention before waking, so a burst of messages becomes one run.
    wake_debounce_seconds: float = 3.0
    # At most this many runs at once, and this many per mode per hour (on top of each agent's own cap).
    wake_concurrency: int = 4
    wake_hourly_limit: int = 60
    # Agent messages in a row in one thread (without the owner) before agents stop waking for it. 0 = off.
    wake_thread_hops: int = 8
    # Wake tokens (bbw_...) handed to webhook and command runs expire after this many minutes.
    wake_token_minutes: int = 30
    # Keys for the built-in runners. ANTHROPIC_API_KEY, OPENAI_API_KEY and XAI_API_KEY work too.
    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    # Point the "openai" provider at any OpenAI-compatible gateway; its key goes only here.
    openai_base_url: str = "https://api.openai.com/v1"
    xai_api_key: str | None = None

    # Auto-answers: when an agent asks the owner something a standing order already settles, reply from the
    # order (with an undo). Each mode turns it on in the console; it needs the Anthropic key above.
    auto_answer_model: str = "claude-opus-5-5"
    auto_answer_effort: Literal["low", "medium", "high"] = "low"
    # Checks per mode per hour, at most. Past this, questions simply wait for the owner.
    auto_answer_hourly_limit: int = 30

    # Accounts, for running Backbone as a service: people sign up with email and password and get their own
    # modes, air-gapped from yours and each other's. closed: only accounts made with `backbone user add`;
    # invite: with a code from `backbone invite`; open: anyone who finds the page. The admin token keeps
    # working either way and owns the server's own modes.
    signups: Literal["closed", "invite", "open"] = "closed"
    # Limits per account: modes, agents per mode, and API requests per minute per mode (agents included).
    account_modes: int = 3
    account_agents: int = 25
    account_requests_per_minute: int = 600
    # Linked from the sign-in page, and needed for a connector directory listing (docs/directory.md).
    privacy_url: str | None = None
    terms_url: str | None = None
    support_url: str | None = None
    # ChatGPT's app directory asks you to serve a token at /.well-known/openai-apps-challenge. Paste it here.
    openai_apps_challenge: str | None = None

    # Slack, Teams and Outlook connections (Integrations page).
    # How long a question for you waits in Backbone before it's sent to Slack, Teams or email: if you read
    # it in the console first (or a standing order answers it), nothing is sent.
    chat_ping_delay_seconds: float = 45
    slack_api_url: str = "https://slack.com/api"  # changed only by tests

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"

    @cached_property
    def resolved_database_url(self) -> str:
        if self.database_url:
            return self.database_url
        return f"sqlite+aiosqlite:///{(self.data_dir / 'backbone.db').resolve()}"

    @property
    def is_sqlite(self) -> bool:
        return self.resolved_database_url.startswith("sqlite")

    @property
    def secure_cookies(self) -> bool:
        return bool(self.public_url and self.public_url.startswith("https://"))

    @property
    def base_url(self) -> str:
        if self.public_url:
            return self.public_url.rstrip("/")
        host = "localhost" if self.host in ("0.0.0.0", "127.0.0.1", "::") else self.host  # noqa: S104
        return f"http://{host}:{self.port}"

    def mcp_allowed_hosts(self) -> list[str]:
        hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*", "127.0.0.1", "localhost", "host.docker.internal:*"]
        if self.public_url:
            netloc = urlsplit(self.public_url).netloc
            hosts += [netloc, f"{netloc}:*"]
        for h in self.allowed_hosts:
            hosts += [h, f"{h}:*"]
        return hosts

    def own_hostnames(self) -> set[str]:
        """Host names (no port) this server answers to: loopback, the public URL, allowed_hosts."""
        names = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}
        if self.public_url:
            names.add((urlsplit(self.public_url).hostname or "").lower())
        names.update(h.lower().split(":")[0] for h in self.allowed_hosts)
        return names

    def public_base(self, scheme: str, host: str | None) -> str:
        """The base URL a caller reached us at, for OAuth metadata. The public URL wins when set;
        otherwise the request's own host, if it is one of ours, so localhost and 127.0.0.1 both work."""
        if self.public_url:
            return self.public_url.rstrip("/")
        if host:
            hostname = (urlsplit(f"//{host}").hostname or "").lower()
            if hostname in self.own_hostnames() and scheme in ("http", "https"):
                return f"{scheme}://{host}"
        return self.base_url

    def mcp_allowed_origins(self) -> list[str]:
        origins = ["http://127.0.0.1:*", "http://localhost:*"]
        if self.public_url:
            parts = urlsplit(self.public_url)
            origins.append(f"{parts.scheme}://{parts.netloc}")
        origins += [o.rstrip("/") for o in self.cors_origins]
        return origins

    def _secret_file(self, name: str, nbytes: int, prefix: str = "") -> str:
        path = self.data_dir / name
        if path.exists():
            return path.read_text().strip()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        value = prefix + secrets.token_urlsafe(nbytes)
        path.touch(mode=0o600)
        path.write_text(value + "\n")
        return value

    @cached_property
    def effective_admin_token(self) -> str:
        return self.admin_token or self._secret_file("admin_token", 32, prefix="bba_")

    @cached_property
    def effective_secret_key(self) -> str:
        return self.secret_key or self._secret_file("secret_key", 48)

    @property
    def admin_token_generated(self) -> bool:
        return not self.admin_token


def load_settings(**overrides: object) -> Settings:
    return Settings(**overrides)  # type: ignore[arg-type]
