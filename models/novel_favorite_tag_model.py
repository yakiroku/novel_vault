from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models import Base
from settings import LOCAL_TZ

if TYPE_CHECKING:
    from models.novel_favorite_model import NovelFavoriteModel


class NovelFavoriteTagModel(Base):
    """小説のお気に入りタグ（グループ分け用）"""

    __tablename__ = "novel_favorite_tags"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(LOCAL_TZ), nullable=False
    )

    favorites: Mapped[list["NovelFavoriteModel"]] = relationship(
        "NovelFavoriteModel", back_populates="favorite_tag"
    )
