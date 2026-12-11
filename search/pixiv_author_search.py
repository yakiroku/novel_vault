import logging
import time
import urllib.parse
from typing import Any

from db.db_session_manager import DBSessionManager
from repositories.services.pixiv_author_service import PixivAuthorService
from search.novel_search_interface import NovelSearchInterface
from shared.enums.site import Site
from shared.schemas.novel_summary import NovelSummary
from util.env_config_loader import EnvConfigLoader
from util.text_normalize import has_foreign_language_tag

logger = logging.getLogger(__name__)


class PixivAuthorSearch(NovelSearchInterface):
    """登録されたpixiv著者（ユーザーID）の小説を集める"""

    # 通常時に1著者あたり取得するページ数（1ページ30件）
    MAX_PAGES: int = 1
    # 初回登録時に全件取得する際の上限ページ数（安全のための上限）
    MAX_BACKFILL_PAGES: int = 100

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

        api = self._get_api()
        summaries: dict[str, NovelSummary] = {}
        for author in authors:
            if self._api_override is None:
                # 実APIへの連続アクセスを抑える
                time.sleep(1.0)
            novels, completed = self._fetch_novels_by_author(api, author)
            for novel in novels:
                summaries.setdefault(novel.source_url, novel)
            if not author.backfilled and completed:
                # 全ページ取得できた著者は、次回から最新1ページのみ取得する
                with DBSessionManager.auto_commit_session() as session:
                    PixivAuthorService(session).mark_backfilled(author.id)
        return list(summaries.values())

    def _fetch_novels_by_author(self, api: Any, author) -> tuple[list[NovelSummary], bool]:
        user_id = author.user_id
        max_pages = self.MAX_PAGES if author.backfilled else self.MAX_BACKFILL_PAGES
        results: list[NovelSummary] = []
        offset: str | None = None
        completed = False
        for _ in range(max_pages):
            response = api.user_novels(user_id, offset=offset)
            error = response.get("error") if isinstance(response, dict) else None
            if error:
                message = ""
                if isinstance(error, dict):
                    message = str(error.get("user_message") or error.get("message") or "")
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
                if has_foreign_language_tag(tag_names):
                    continue
                # 年齢制限は区分1のみを集める（全年齢・区分2は除く）
                if novel.get("x_restrict") != 1:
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
