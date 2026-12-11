"""mode settings: who the mode is for (profile) and how much it does on its own (autonomy)

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-11 22:10:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Plain ADD COLUMN: a batch rebuild of workspaces would cascade-delete everything in the mode.
    op.add_column("workspaces", sa.Column("settings", sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        op.drop_column("workspaces", "settings")
