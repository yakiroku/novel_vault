from datetime import datetime
from sqlalchemy.orm import Session

from models.novel_model import NovelModel
from repositories.queries.novel_queries import NovelQueries
from settings import LOCAL_TZ
from shared.schemas.novel_metadata import NovelMetadata
from shared.schemas.novel_summary import NovelSummary
from util.text_normalize import (
    is_duplicate_work,
    normalize_work_key_part,
    strong_author_key,
)


class NovelService:
    def __init__(self, session: Session):
        self.session = session
        self.query = NovelQueries(session)
        # 重複判定用の索引（初回判定時に全小説から構築し、判定のたびに更新する）
        self._works_by_id: dict[int, tuple[str, str]] | None = None
        self._ids_by_title_key: dict[str, list[int]] = {}
        self._ids_by_author_key: dict[str, list[int]] = {}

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

    def refresh_duplicate_relation(
        self, novel_id: int, title: str, author: str
    ) -> int | None:
        """
        別サイトの同一作品との重複関係を更新する。

        タイトルが一致（軽微な差異を許容）し著者が同一人物の表記ゆれである
        小説が他にある場合、より先に登録された小説を正としてこの小説の
        duplicate_of_idにそのIDを設定する。重複が無ければNoneにする。
        正（先登録）の小説のIDを返し、重複でない場合はNoneを返す。
        """
        if self._works_by_id is None:
            self._works_by_id = {}
            for other_id, other_title, other_author in self.query.get_duplicate_index_rows():
                self._works_by_id[other_id] = (other_title, other_author)
                self._add_to_duplicate_index(other_id, other_title, other_author)

        # 候補は「タイトル正規化キー一致」または「著者正規化キー一致」の小説に絞る
        title_key = normalize_work_key_part(title)
        author_key = strong_author_key(author)
        candidate_ids = set(self._ids_by_title_key.get(title_key, []))
        if author_key:
            candidate_ids.update(self._ids_by_author_key.get(author_key, []))
        candidate_ids.discard(novel_id)

        matched_ids = [
            other_id
            for other_id in candidate_ids
            if other_id in self._works_by_id
            and is_duplicate_work(title, author, *self._works_by_id[other_id])
        ]

        # グループ内で最も先に登録された小説を正とする
        group_min_id = min([novel_id, *matched_ids])
        duplicate_of_id = group_min_id if group_min_id != novel_id else None
        self.query.set_duplicate_of(novel_id, duplicate_of_id)

        # 索引を今回のタイトル・著者で更新する（同一処理内の後続判定に効かせる）
        self._remove_from_duplicate_index(novel_id)
        self._works_by_id[novel_id] = (title, author)
        self._add_to_duplicate_index(novel_id, title, author)

        return duplicate_of_id

    def _add_to_duplicate_index(self, novel_id: int, title: str, author: str) -> None:
        self._ids_by_title_key.setdefault(normalize_work_key_part(title), []).append(novel_id)
        author_key = strong_author_key(author)
        if author_key:
            self._ids_by_author_key.setdefault(author_key, []).append(novel_id)

    def _remove_from_duplicate_index(self, novel_id: int) -> None:
        old = (self._works_by_id or {}).get(novel_id)
        if old is None:
            return
        old_title, old_author = old
        for index, key in (
            (self._ids_by_title_key, normalize_work_key_part(old_title)),
            (self._ids_by_author_key, strong_author_key(old_author)),
        ):
            ids = index.get(key)
            if ids and novel_id in ids:
                ids.remove(novel_id)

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