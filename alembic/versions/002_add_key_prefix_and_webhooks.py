"""Add key_prefix to api_keys and create webhooks table

Revision ID: 002
Revises: 001
Create Date: 2026-03-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "002"
down_revision: Union[str, None] = "001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Add key_prefix column to api_keys (nullable for backwards compat with existing keys)
    op.add_column("api_keys", sa.Column("key_prefix", sa.String(length=8), nullable=True))
    op.create_index("ix_api_keys_prefix_active", "api_keys", ["key_prefix", "is_active"])

    # Create webhooks table
    op.create_table(
        "webhooks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("url", sa.String(length=500), nullable=False),
        sa.Column("events", sa.JSON(), nullable=False),
        sa.Column("secret", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("webhooks")
    op.drop_index("ix_api_keys_prefix_active", table_name="api_keys")
    op.drop_column("api_keys", "key_prefix")
