"""add search_authors.backfilled

Revision ID: b3c4d5e6f7a8
Revises: a2b3c4d5e6f7
Create Date: 2026-12-11

現在の本番DBへは `ALTER TABLE search_authors ADD COLUMN backfilled BOOLEAN NOT NULL DEFAULT 0`
で先行適用する運用を想定する（アプリはこのカラムを前提に動作するため、
マージと前後して速やかに適用すること）。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b3c4d5e6f7a8"
down_revision: Union[str, None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "search_authors",
        sa.Column(
            "backfilled", sa.Boolean(), server_default=sa.false(), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_column("search_authors", "backfilled")
