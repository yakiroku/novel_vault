"""add novels.tag_exclusion_exempt

Revision ID: b8c9d0e1f2a3
Revises: fa7b0c1d2e3f
Create Date: 2026-12-11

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
