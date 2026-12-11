"""add search_tags.enabled / search_authors.enabled

Revision ID: d4e5f6a7b8c9
Revises: b8c9d0e1f2a3
Create Date: 2026-12-11

現在の本番DBへは `ALTER TABLE search_tags ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT 1`
と `ALTER TABLE search_authors ADD COLUMN enabled BOOLEAN NOT NULL DEFAULT 1`
で先行適用する運用を想定する（アプリはこのカラムを前提に動作するため、
マージと前後して速やかに適用すること）。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "b8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "search_tags",
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )
    op.add_column(
        "search_authors",
        sa.Column("enabled", sa.Boolean(), server_default=sa.true(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("search_authors", "enabled")
    op.drop_column("search_tags", "enabled")
