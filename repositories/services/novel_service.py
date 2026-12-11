from datetime import datetime
from sqlalchemy.orm import Session

from models.novel_model import NovelModel
from repositories.queries.novel_queries import NovelQueries
from settings import LOCAL_TZ
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary


class NovelService:
    def __init__(self, session: Session):
        self.session = session
        self.query = NovelQueries(session)

    def update(self, source_url: str, novel_metadata: NovelMetadata) -> NovelModel | None:
        return self.query.update(
            source_url=source_url,
            title=novel_metadata.title,
            author=novel_metadata.author,
            description=novel_metadata.description,
            tags=novel_metadata.tags,
            last_posted_at=novel_metadata.last_posted_at,
        )

    def update_completed(self, source_url: str, completed: bool) -> NovelModel | None:
        novel = self.query.get_nobel_by_source_url(source_url)
        if novel:
            novel.completed = completed
            return novel

    def upsert_novel_list(self, novel_list: list[NovelSummary]):
        # 既存の小説のsource_urlだけを一括取得（全カラムの読み込みは不要）
        existing_source_urls = {url for (url,) in self.session.query(NovelModel.source_url).all()}

        # 入力リストを処理
        for novel in novel_list:
            # すでに存在している場合はスキップ
            if novel.source_url in existing_source_urls:
                continue

            # 存在しない場合は新規挿入
            self.query.insert(
                title=novel.title,
                author="",
                description="",
                tags=[],
                last_posted_at=datetime(1970, 1, 1, 0, 0, 0, tzinfo=LOCAL_TZ),
                source_url=novel.source_url,
                site=novel.site.value,
            )

            # 新規挿入した小説のURLを集合に追加
            existing_source_urls.add(novel.source_url)

    def get_check_novel_list(self) -> list[NovelModel]:
        return self.query.get_check_novel_list()

    def exclude_novel(self, novel_id: int) -> None:
        """
        指定された小説を除外する。

        :param session: データベースセッション
        :param novel_id: 除外する小説のID
        """
        self.query.exclude_novel(novel_id)

    def restore_novel(self, novel_id: int) -> None:
        """
        指定された小説の除外フラグを解除する。

        :param session: データベースセッション
        :param novel_id: 除外を解除する小説のID
        """
        self.query.restore_novel(novel_id)

    def delete_novel(self, novel_id: int) -> None:
        """
        指定された小説を削除する。

        :param session: データベースセッション
        :param novel_id: 削除する小説のID
        """
        self.query.delete_novel(novel_id)

    def delete_local_novel(self, novel_id: int) -> bool:
        """
        ローカル小説（PDF/MHTML登録分）を関連データごと完全に削除する。

        対象外（存在しない/Web小説）の場合はFalseを返す。
        """
        return self.query.delete_local_novel(novel_id)

    def excluded_novels(self) -> list[NovelModel]:
        return self.query.excluded_novels()

    def search_excluded_novels(
        self, keyword: str, limit: int, offset: int
    ) -> tuple[list[NovelModel], int]:
        return self.query.search_excluded_novels(keyword, limit, offset)