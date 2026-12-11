"""accounts: users, invites, and the account that owns each mode

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11 05:13:01.074554
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("session_epoch", sa.Integer(), nullable=False),
        sa.Column("keys", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sign_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        sa.UniqueConstraint("email", name=op.f("uq_users_email")),
    )
    op.create_table(
        "invites",
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("used_by", sa.String(length=32), nullable=True),
        sa.ForeignKeyConstraint(["used_by"], ["users.id"], name=op.f("fk_invites_used_by_users"), ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("code_hash", name=op.f("pk_invites")),
    )
    # Not a batch operation: on SQLite that rebuilds the workspaces table, and dropping the old copy with
    # foreign keys on would cascade into every table that points at it. ADD COLUMN ... REFERENCES is safe.
    if op.get_bind().dialect.name == "sqlite":
        op.execute("ALTER TABLE workspaces ADD COLUMN owner_user_id VARCHAR(32) REFERENCES users (id)")
    else:
        op.add_column("workspaces", sa.Column("owner_user_id", sa.String(length=32), nullable=True))
        op.create_foreign_key(
            op.f("fk_workspaces_owner_user_id_users"), "workspaces", "users", ["owner_user_id"], ["id"]
        )
    op.create_index(op.f("ix_workspaces_owner_user_id"), "workspaces", ["owner_user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_workspaces_owner_user_id"), table_name="workspaces")
    # SQLite can't drop a column that has a foreign key without rebuilding the table (see above), so there
    # the column stays, unused.
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint(op.f("fk_workspaces_owner_user_id_users"), "workspaces", type_="foreignkey")
        op.drop_column("workspaces", "owner_user_id")

    op.drop_table("invites")
    op.drop_table("users")
