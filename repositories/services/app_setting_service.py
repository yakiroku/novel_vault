from sqlalchemy.orm import Session

from models.app_setting_model import AppSettingModel
from repositories.queries.app_setting_queries import AppSettingQueries


class AppSettingService:
    """DBで管理するアプリケーション設定（未設定時はコード側の既定値を使う）"""

    # 設定キー → 未設定時の既定値（文字列で保持する）
    DEFAULTS: dict[str, str] = {
        "pixiv_tag_search_pages": "3",
        "pixiv_author_search_pages": "1",
        "pixiv_author_backfill_max_pages": "100",
        "pixiv_api_interval_seconds": "1.0",
        "pixiv_allowed_x_restricts": "1",
        "pixiv_foreign_language_filter_enabled": "true",
        "results_per_page": "50",
        "pdf_preview_ttl_seconds": "3600",
        # ノクターン側の取得ページ数（著者は初回に全件取得し、通常時はこのページ数）
        "nocturne_tag_search_pages": "1",
        "nocturne_author_search_pages": "1",
    }

    def __init__(self, session: Session):
        self.session = session
        self.query = AppSettingQueries(session)
        self._cache: dict[str, str] | None = None

    def get_all(self) -> dict[str, str]:
        """既定値とDB保存値を合わせた全設定を返す"""
        if self._cache is None:
            merged = dict(self.DEFAULTS)
            merged.update(self.query.get_all())
            self._cache = merged
        return dict(self._cache)

    def get(self, key: str) -> str:
        return self.get_all().get(key, self.DEFAULTS.get(key, ""))

    def get_int(self, key: str) -> int:
        try:
            return int(float(self.get(key)))
        except (TypeError, ValueError):
            return int(float(self.DEFAULTS.get(key, "0")))

    def get_float(self, key: str) -> float:
        try:
            return float(self.get(key))
        except (TypeError, ValueError):
            return float(self.DEFAULTS.get(key, "0"))

    def get_bool(self, key: str) -> bool:
        return self.get(key).strip().casefold() in ("true", "1", "yes", "on")

    def get_allowed_x_restricts(self) -> set[int]:
        """pixivで収集対象とする年齢制限（x_restrict）の集合を返す"""
        allowed: set[int] = set()
        for part in self.get("pixiv_allowed_x_restricts").split(","):
            part = part.strip()
            if part.isdigit() and int(part) in (0, 1, 2):
                allowed.add(int(part))
        return allowed or {1}

    def set_many(self, values: dict[str, str]) -> None:
        self.query.set_many(values)
        self._cache = None
