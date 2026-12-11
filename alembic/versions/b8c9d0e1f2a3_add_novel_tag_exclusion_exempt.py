"""add novels.tag_exclusion_exempt

Revision ID: b8c9d0e1f2a3
Revises: fa7b0c1d2e3f
Create Date: 2026-12-11

現在の本番DBへは `ALTER TABLE novels ADD COLUMN tag_exclusion_exempt BOOLEAN NOT NULL DEFAULT 0`
で先行適用する運用を想定する（アプリはこのカラムを前提に動作するため、
マージと前後して速やかに適用すること）。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, None] = "fa7b0c1d2e3f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "novels",
        sa.Column(
            "tag_exclusion_exempt",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_novels_tag_exclusion_exempt", "novels", ["tag_exclusion_exempt"]
    )


def downgrade() -> None:
    op.drop_index("ix_novels_tag_exclusion_exempt", table_name="novels")
    op.drop_column("novels", "tag_exclusion_exempt")
