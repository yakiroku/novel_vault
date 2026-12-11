from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models import Base
from settings import LOCAL_TZ

if TYPE_CHECKING:
    from models.novel_favorite_tag_model import NovelFavoriteTagModel
    from models.novel_model import NovelModel


class NovelFavoriteModel(Base):
    """小説のお気に入り登録（小説 × お気に入りタグ）"""

    __tablename__ = "novel_favorites"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    novel_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("novels.id"), nullable=False, index=True
    )
    favorite_tag_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("novel_favorite_tags.id"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(LOCAL_TZ), nullable=False
    )

    novel: Mapped["NovelModel"] = relationship("NovelModel")
    favorite_tag: Mapped["NovelFavoriteTagModel"] = relationship(
        "NovelFavoriteTagModel", back_populates="favorites"
    )

    __table_args__ = (
        UniqueConstraint(
            "novel_id", "favorite_tag_id", name="uq_novel_favorites_novel_tag"
        ),
    )
