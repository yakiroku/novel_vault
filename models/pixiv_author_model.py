from datetime import datetime
from models import Base
from settings import LOCAL_TZ
from sqlalchemy import Boolean, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


class PixivAuthorModel(Base):
    """
    pixiv収集の対象著者を管理するモデル（pixivユーザーIDで登録する）
    """

    __tablename__ = "pixiv_authors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # 管理画面での識別用ラベル（任意。空欄の場合はIDのみで表示する）
    name: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    # Falseの間は検索対象から外す（一時停止）
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 初回だけ全ページを取得してバックフィル済みかどうか（通常は最新1ページのみ）
    backfilled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(LOCAL_TZ)
    )

    # ユニーク制約に名前を付ける
    __table_args__ = (
        UniqueConstraint('user_id', name='uq_pixiv_authors_user_id'),
    )
