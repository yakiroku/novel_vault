import logging
import time
import urllib.parse
from typing import Any

from db.db_session_manager import DBSessionManager
from repositories.services.app_setting_service import AppSettingService
from repositories.services.pixiv_author_service import PixivAuthorService
from search.novel_search_interface import NovelSearchInterface
from shared.enums.site import Site
from shared.schemas.novel_summary import NovelSummary
from util.env_config_loader import EnvConfigLoader
from util.text_normalize import has_foreign_language_tag, has_simplified_chinese_only_char

logger = logging.getLogger(__name__)


class PixivAuthorSearch(NovelSearchInterface):
    """登録されたpixiv著者（ユーザーID）の小説を集める"""

    def __init__(self, api: Any = None):
        self._api_override = api

    def _get_api(self) -> Any:
        if self._api_override is not None:
            return self._api_override
        from pixivpy3 import AppPixivAPI

        api = AppPixivAPI()
        api.auth(refresh_token=EnvConfigLoader.get_variable("PIXIV_REFRESH_TOKEN"))
        return api

    def fetch_novel_list(self) -> list[NovelSummary]:
        """有効なpixiv著者ごとに小説一覧を取得し、重複を除いた一覧を返す"""
        with DBSessionManager.session() as session:
            authors = PixivAuthorService(session).get_active()
            settings = AppSettingService(session)
            normal_pages = settings.get_int("pixiv_author_search_pages")
            backfill_pages = settings.get_int("pixiv_author_backfill_max_pages")
            interval = settings.get_float("pixiv_api_interval_seconds")
            allowed_x_restricts = settings.get_allowed_x_restricts()
            foreign_filter_enabled = settings.get_bool(
                "pixiv_foreign_language_filter_enabled"
            )

        api = self._get_api()
        summaries: dict[str, NovelSummary] = {}
        for author in authors:
            if self._api_override is None:
                # 実APIへの連続アクセスを抑える
                time.sleep(interval)
            novels, completed = self._fetch_novels_by_author(
                api,
                author,
                max_pages=normal_pages if author.backfilled else backfill_pages,
                interval=interval,
                allowed_x_restricts=allowed_x_restricts,
                foreign_filter_enabled=foreign_filter_enabled,
            )
            for novel in novels:
                summaries.setdefault(novel.source_url, novel)
            if not author.backfilled and completed:
                # 全ページ取得できた著者は、次回から最新1ページのみ取得する
                with DBSessionManager.auto_commit_session() as session:
                    PixivAuthorService(session).mark_backfilled(author.id)
        return list(summaries.values())

    def _fetch_novels_by_author(
        self,
        api: Any,
        author,
        *,
        max_pages: int,
        interval: float,
        allowed_x_restricts: set[int],
        foreign_filter_enabled: bool,
    ) -> tuple[list[NovelSummary], bool]:
        user_id = author.user_id
        results: list[NovelSummary] = []
        offset: str | None = None
        completed = False
        for page_index in range(max_pages):
            if page_index > 0 and self._api_override is None:
                time.sleep(interval)
            response = api.user_novels(user_id, offset=offset)
            error = response.get("error") if isinstance(response, dict) else None
            if error:
                message = ""
                if isinstance(error, dict):
                    message = str(error.get("user_message") or error.get("message") or "")
                if "invalid_grant" in message or "Access Token" in message:
                    api.auth(refresh_token=api.refresh_token)
                    response = api.user_novels(user_id, offset=offset)
                    error = response.get("error") if isinstance(response, dict) else None
                    if isinstance(error, dict):
                        message = str(
                            error.get("user_message") or error.get("message") or ""
                        )
                if "rate limit" in message.lower() or "too many" in message.lower():
                    time.sleep(60)
                    response = api.user_novels(user_id, offset=offset)
                    error = response.get("error") if isinstance(response, dict) else None
                if error:
                    logger.warning(
                        "pixiv著者検索に失敗しました (user_id=%s): %s", user_id, error
                    )
                    break

            for novel in response.get("novels") or []:
                # 外国語版の作品は収集対象にしない
                tag_names = [
                    t.get("name") or ""
                    for t in novel.get("tags") or []
                    if isinstance(t, dict)
                ]
                if foreign_filter_enabled and (
                    has_foreign_language_tag(tag_names)
                    or has_simplified_chinese_only_char(novel.get("title") or "")
                ):
                    continue
                if novel.get("x_restrict") not in allowed_x_restricts:
                    continue
                series = novel.get("series")
                if series:
                    results.append(
                        NovelSummary(
                            title=series.get("title") or novel.get("title") or "",
                            source_url=(
                                f"https://www.pixiv.net/novel/series/{series.get('id')}"
                            ),
                            site=Site.PIXIV,
                        )
                    )
                else:
                    results.append(
                        NovelSummary(
                            title=novel.get("title") or "",
                            source_url=(
                                f"https://www.pixiv.net/novel/show.php?id={novel.get('id')}"
                            ),
                            site=Site.PIXIV,
                        )
                    )

            next_url = response.get("next_url")
            if not next_url:
                completed = True
                break
            offset = urllib.parse.parse_qs(urllib.parse.urlparse(next_url).query).get(
                "offset", [None]
            )[0]
            if not offset:
                completed = True
                break
        return results, completed
