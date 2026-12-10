"""add favorite tables

Revision ID: fa7b0c1d2e3f
Revises: 2be3b30fcb0d
Create Date: 2026-12-11

現在の本番DBには既に同名テーブルが存在するため、このマイグレーションは
新規DBの初期構築用。現在のDBでalembicを実行する場合は既存テーブルとの
重複に注意すること（アプリ自体はマイグレーションなしで動作する）。
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "fa7b0c1d2e3f"
down_revision: Union[str, None] = "2be3b30fcb0d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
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
    op.create_index("ix_novel_favorites_novel_id", "novel_favorites", ["novel_id"])
    op.create_index(
        "ix_novel_favorites_favorite_tag_id", "novel_favorites", ["favorite_tag_id"]
    )

    op.create_table(
        "chapter_favorite_tags",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name", name="uq_chapter_favorite_tags_name"),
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
    op.create_index("ix_chapter_favorites_chapter_id", "chapter_favorites", ["chapter_id"])
    op.create_index(
        "ix_chapter_favorites_favorite_tag_id", "chapter_favorites", ["favorite_tag_id"]
    )


def downgrade() -> None:
    op.drop_table("chapter_favorites")
    op.drop_table("chapter_favorite_tags")
    op.drop_table("novel_favorites")
    op.drop_table("novel_favorite_tags")
