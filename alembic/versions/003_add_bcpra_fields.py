"""Add BCPRA fields to jobs table

Revision ID: 003
Revises: 002
Create Date: 2026-03-22
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("target_size_bytes", sa.Integer(), nullable=True))
    op.add_column("jobs", sa.Column("target_compression_ratio", sa.Float(), nullable=True))
    op.add_column("jobs", sa.Column("bcpra_metadata", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "bcpra_metadata")
    op.drop_column("jobs", "target_compression_ratio")
    op.drop_column("jobs", "target_size_bytes")
