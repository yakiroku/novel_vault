"""add novels.duplicate_of_id

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-12-11

現在の本番DBへは `ALTER TABLE novels ADD COLUMN duplicate_of_id INT NULL`
で先行適用する運用を想定する（アプリはこのカラムを前提に動作するため、
マージと前後して速やかに適用すること）。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e5f6a7b8c9d0"
down_revision: Union[str, None] = "d4e5f6a7b8c9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "novels",
        sa.Column(
            "duplicate_of_id",
            sa.Integer(),
            sa.ForeignKey("novels.id"),
            nullable=True,
        ),
    )
    op.create_index(
        "ix_novels_duplicate_of_id", "novels", ["duplicate_of_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_novels_duplicate_of_id", table_name="novels")
    op.drop_column("novels", "duplicate_of_id")
