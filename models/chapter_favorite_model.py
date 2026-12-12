from datetime import datetime
from typing import TYPE_CHECKING

from models import Base
from settings import LOCAL_TZ
from sqlalchemy import DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

if TYPE_CHECKING:
    from models.chapter_favorite_tag_model import ChapterFavoriteTagModel
    from models.chapter_model import ChapterModel


class ChapterFavoriteModel(Base):
    """小説のお気に入り（章単位）モデル"""

    __tablename__ = "chapter_favorites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    """id"""
    chapter_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chapters.id"), nullable=False, index=True
    )
    """章のid"""
    favorite_tag_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("chapter_favorite_tags.id"), nullable=False, index=True
    )
    """お気に入りタグのid"""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(LOCAL_TZ), nullable=False
    )
    """作成日時"""

    # リレーション
    chapter: Mapped["ChapterModel"] = relationship("ChapterModel")
    favorite_tag: Mapped["ChapterFavoriteTagModel"] = relationship(
        "ChapterFavoriteTagModel", back_populates="favorites"
    )

    # 制約の名前を付ける
    __table_args__ = (
        UniqueConstraint(
            "chapter_id", "favorite_tag_id", name="uq_chapter_favorites_chapter_tag"
        ),
    )
