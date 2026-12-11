"""Test fixtures: a real server (uvicorn in a thread) on a fresh database per test.

SQLite by default. Set BACKBONE_TEST_POSTGRES_URL (e.g. postgresql+asyncpg://postgres@localhost:5432/postgres)
to run the same suite against Postgres: each test gets its own throwaway database."""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from backbone.app import create_app
from backbone.config import Settings
from backbone.db.engine import Database

ADMIN = "bba_test_admin_token"
PG_URL = os.environ.get("BACKBONE_TEST_POSTGRES_URL")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@dataclass
class Server:
    url: str
    settings: Settings
    app: Any

    def client(self, token: str | None = ADMIN, **kw: Any) -> httpx2.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx2.AsyncClient(base_url=self.url, headers=headers, timeout=90, **kw)

    async def add_agent(self, agent_id: str, **kw: Any) -> str:
        async with self.client() as c:
            r = await c.post("/api/v1/agents", json={"id": agent_id, **kw})
            assert r.status_code == 201, r.text
            return r.json()["token"]

    @contextlib.asynccontextmanager
    async def db_session(self) -> AsyncIterator[Any]:
        """A service-layer session on the test's own event loop (the server's pool belongs to its loop)."""
        db = Database(self.settings.resolved_database_url)
        try:
            async with db.session() as s:
                yield s
        finally:
            await db.dispose()

    @contextlib.asynccontextmanager
    async def mcp(self, token: str) -> AsyncIterator[Client]:
        async with (
            httpx2.AsyncClient(headers={"Authorization": f"Bearer {token}"}, timeout=90) as hc,
            Client(streamable_http_client(f"{self.url}/mcp", http_client=hc)) as c,
        ):
            yield c


def _pg_admin(sql: str) -> None:
    import asyncpg  # only needed for the Postgres run

    async def go() -> None:
        conn = await asyncpg.connect(PG_URL.replace("postgresql+asyncpg://", "postgresql://"))
        try:
            await conn.execute(sql)
        finally:
            await conn.close()

    asyncio.run(go())


@pytest.fixture
def database_url() -> Iterator[str | None]:
    if not PG_URL:
        yield None
        return
    name = f"bb_test_{uuid.uuid4().hex[:12]}"
    _pg_admin(f'CREATE DATABASE "{name}"')
    yield PG_URL.rsplit("/", 1)[0] + "/" + name
    _pg_admin(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def settings(tmp_path: Path, database_url: str | None) -> Settings:
    return Settings(
        database_url=database_url,
        data_dir=tmp_path,
        admin_token=ADMIN,
        secret_key="test-secret",
        port=_free_port(),
        log_level="WARNING",
        max_wait_seconds=20,
    )


@pytest.fixture
def server(settings: Settings) -> Iterator[Server]:
    app = create_app(settings)
    config = uvicorn.Config(app, host="127.0.0.1", port=settings.port, log_config=None, access_log=False, lifespan="on")
    srv = uvicorn.Server(config)
    thread = threading.Thread(target=lambda: asyncio.run(srv.serve()), daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not srv.started:
        if time.time() > deadline or not thread.is_alive():
            raise RuntimeError("server did not start")
        time.sleep(0.02)
    yield Server(url=f"http://127.0.0.1:{settings.port}", settings=settings, app=app)
    srv.should_exit = True
    thread.join(timeout=15)


def structured(result: Any) -> dict[str, Any]:
    """The JSON a tool returned (structured content, or the JSON text block)."""
    import json

    assert not result.is_error, result.content[0].text if result.content else result
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)
