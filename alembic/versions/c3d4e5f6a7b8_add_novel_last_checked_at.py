"""add novels.last_checked_at

Revision ID: c3d4e5f6a7b8
Revises: b3c4d5e6f7a8
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b3c4d5e6f7a8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "novels",
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_novels_last_checked_at", "novels", ["last_checked_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_novels_last_checked_at", table_name="novels")
    op.drop_column("novels", "last_checked_at")
