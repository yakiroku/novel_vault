from bs4 import BeautifulSoup
import requests
from db.db_session_manager import DBSessionManager
from exceptions.missing_data_exception import MissingDataException
from models.search_tag_model import SearchTagModel
from repositories.services.app_setting_service import AppSettingService
from repositories.services.search_tag_service import SearchTagService
from search.novel_search_interface import NovelSearchInterface
from shared.enums.site import Site
from shared.schemas.novel_summary import NovelSummary
from util.env_config_loader import EnvConfigLoader
from util.nocturne_helper import NocturneHelper


class NocturneTagSearch(NovelSearchInterface):

    def fetch_novel_list(self) -> list[NovelSummary]:
        """複数のタグを繰り返し処理して小説の一覧を取得する"""
        all_novels = []
        with DBSessionManager.session() as session:
            max_pages = AppSettingService(session).get_int(
                "nocturne_tag_search_pages"
            )

        for tag in self.get_all_search_tags():
            # 各タグに対応するURLを生成
            url = f"{EnvConfigLoader.get_variable('NOCTURNE_TAG_SEARCH_URL')}{tag.name}"
            all_novels.extend(self.fetch_novels_from_url(url, max_pages=max_pages))
        return all_novels

    def get_all_search_tags(self) -> list[SearchTagModel]:
        # 収集対象として有効なタグだけを使う（一時停止中のタグは除く）
        with DBSessionManager.session() as session:
            search_tag_service = SearchTagService(session)
            return search_tag_service.get_active()
        
    def fetch_novels_from_url(self, url: str, max_pages: int = 1) -> list[NovelSummary]:
        novel_summary_list = []
        for page in range(1, max_pages + 1):
            response = NocturneHelper.request(f"{url}&p={page}")
            response.raise_for_status()

            soup = BeautifulSoup(response.text, "html.parser")
            novels = soup.select("a.tl")  # class="tl" のaタグを全て取得
            if not novels:
                break

            for novel in novels:
                # タイトルを取得
                title = novel.get_text(strip=True)
                if not title:
                    raise MissingDataException(
                        f"タグの小説にタイトルが取得できませんでした。"
                    )

                # URLを取得
                novel_url = novel.get("href")
                if isinstance(novel_url, list):
                    if not novel_url:
                        raise MissingDataException(f"タグの小説にURLリストが空です。")
                    novel_url = novel_url[0]  # 最初のURLを使用
                elif not novel_url:
                    raise MissingDataException(f"タグの小説にURLが取得できませんでした。")

                # 小説情報を追加
                novel_summary_list.append(
                    NovelSummary(title=title, source_url=novel_url, site=Site.NOCTURNE)
                )

        return novel_summary_list
