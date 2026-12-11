"""integration settings and an encrypted vault, for phone keys and chat connections

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-11 18:02:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ADD COLUMN, never a batch rebuild: on SQLite a rebuild drops the old table, which would
    # cascade-delete integration_threads.
    op.add_column("integrations", sa.Column("settings", sa.JSON(), nullable=True))
    op.add_column("integrations", sa.Column("vault", sa.Text(), nullable=True))


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        op.drop_column("integrations", "vault")
        op.drop_column("integrations", "settings")
