import logging
import time
import urllib.parse
from typing import Any

from db.db_session_manager import DBSessionManager
from repositories.services.search_tag_service import SearchTagService
from search.novel_search_interface import NovelSearchInterface
from shared.enums.site import Site
from shared.schemas.novel_summary import NovelSummary
from util.env_config_loader import EnvConfigLoader
from util.text_normalize import has_foreign_language_tag

logger = logging.getLogger(__name__)


class PixivTagSearch(NovelSearchInterface):
    """pixivの小説を、収集タグ（有効なもの）で検索して一覧を取得する"""

    # 1タグあたりの取得ページ数（1ページ30件）。過剰な取得を避けるための上限
    MAX_PAGES: int = 1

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
        """収集タグごとに小説検索を行い、重複を除いた一覧を返す"""
        with DBSessionManager.session() as session:
            tags = SearchTagService(session).get_active()

        api = self._get_api()
        summaries: dict[str, NovelSummary] = {}
        for tag in tags:
            if self._api_override is None:
                # 実APIへの連続アクセスを抑える
                time.sleep(1.0)
            for novel in self._fetch_novels_by_tag(api, tag.name):
                summaries.setdefault(novel.source_url, novel)
        return list(summaries.values())

    def _fetch_novels_by_tag(self, api: Any, tag_name: str) -> list[NovelSummary]:
        results: list[NovelSummary] = []
        offset: str | None = None
        for _ in range(self.MAX_PAGES):
            # 翻訳タグでのマッチと素のキーワードマッチを切ることで、
            # 外国語版の作品が検索結果に混ざるのを抑える
            response = api.search_novel(
                tag_name,
                search_target="partial_match_for_tags",
                sort="date_desc",
                offset=offset,
                include_translated_tag_results="false",
                merge_plain_keyword_results="false",
            )
            error = response.get("error") if isinstance(response, dict) else None
            if error:
                message = ""
                if isinstance(error, dict):
                    message = str(error.get("user_message") or error.get("message") or "")
                if "rate limit" in message.lower() or "too many" in message.lower():
                    time.sleep(60)
                    response = api.search_novel(
                        tag_name,
                        search_target="partial_match_for_tags",
                        sort="date_desc",
                        offset=offset,
                        include_translated_tag_results="false",
                        merge_plain_keyword_results="false",
                    )
                    error = response.get("error") if isinstance(response, dict) else None
                if error:
                    logger.warning("pixivタグ検索に失敗しました (%s): %s", tag_name, error)
                    break

            for novel in response.get("novels") or []:
                # 外国語版の作品は収集対象にしない
                tag_names = [
                    t.get("name") or ""
                    for t in novel.get("tags") or []
                    if isinstance(t, dict)
                ]
                if has_foreign_language_tag(tag_names):
                    continue
                # 年齢制限は区分1のみを集める（全年齢・区分2は除く）
                if novel.get("x_restrict") != 1:
                    continue
                series = novel.get("series")
                if series:
                    # シリーズ作品はシリーズ単位で1つの小説として登録する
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
                break
            offset = urllib.parse.parse_qs(urllib.parse.urlparse(next_url).query).get(
                "offset", [None]
            )[0]
            if not offset:
                break
        return results
