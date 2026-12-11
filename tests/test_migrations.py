"""The migrations must produce exactly the schema the models describe, on every supported database."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy.ext.asyncio import create_async_engine

from backbone.db.models import Base

from .conftest import Server


async def test_migrations_match_models(server: Server) -> None:
    # The server fixture has already run every migration on a fresh database.
    engine = create_async_engine(server.settings.resolved_database_url)
    try:
        async with engine.connect() as conn:
            diff = await conn.run_sync(
                lambda c: compare_metadata(MigrationContext.configure(c, opts={"compare_type": True}), Base.metadata)
            )
    finally:
        await engine.dispose()
    assert diff == [], f"models and migrations differ; generate a new revision: {diff}"
