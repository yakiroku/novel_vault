from datetime import datetime
from models import Base
from settings import LOCAL_TZ
from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


class AppSettingModel(Base):
    """
    アプリケーション設定（キーと値の組）を管理するモデル。

    秘密情報（トークン等）はここには保存しない。環境変数／Secretsで扱う前提。
    """

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(LOCAL_TZ),
        onupdate=lambda: datetime.now(LOCAL_TZ),
        nullable=False,
    )

    __table_args__ = (
        UniqueConstraint('key', name='uq_app_settings_key'),
    )
