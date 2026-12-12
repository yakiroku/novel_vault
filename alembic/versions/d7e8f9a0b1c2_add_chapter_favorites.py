"""add chapter_favorites

Revision ID: d7e8f9a0b1c2
Revises: c3d4e5f6a7b8
Create Date: 2026-12-13
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "d7e8f9a0b1c2"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chapter_favorite_tags",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_chapter_favorite_tags_name"),
    )
    # 既存の小説単位のお気に入りタグ定義を章単位用にもコピーする（IDを維持する）
    op.execute(
        """
        INSERT INTO chapter_favorite_tags (id, name, created_at)
        SELECT id, name, created_at FROM novel_favorite_tags
        """
    )
    op.create_table(
        "chapter_favorites",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("chapter_id", sa.Integer(), nullable=False),
        sa.Column("favorite_tag_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["chapter_id"], ["chapters.id"]),
        sa.ForeignKeyConstraint(["favorite_tag_id"], ["chapter_favorite_tags.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "chapter_id", "favorite_tag_id", name="uq_chapter_favorites_chapter_tag"
        ),
    )
    op.create_index(
        "ix_chapter_favorites_chapter_id", "chapter_favorites", ["chapter_id"]
    )
    op.create_index(
        "ix_chapter_favorites_favorite_tag_id",
        "chapter_favorites",
        ["favorite_tag_id"],
    )
    # 小説単位のお気に入りテーブルは不要になったため削除する
    op.drop_table("novel_favorites")
    op.drop_table("novel_favorite_tags")


def downgrade() -> None:
    op.drop_table("chapter_favorites")
    op.drop_table("chapter_favorite_tags")
    op.create_table(
        "novel_favorite_tags",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_novel_favorite_tags_name"),
    )
    op.create_table(
        "novel_favorites",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("novel_id", sa.Integer(), nullable=False),
        sa.Column("favorite_tag_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["novel_id"], ["novels.id"]),
        sa.ForeignKeyConstraint(["favorite_tag_id"], ["novel_favorite_tags.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "novel_id", "favorite_tag_id", name="uq_novel_favorites_novel_tag"
        ),
    )
