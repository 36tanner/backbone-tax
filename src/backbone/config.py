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
