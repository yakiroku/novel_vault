from collections.abc import Sequence
from datetime import date, datetime
from sqlalchemy import or_
from sqlalchemy.orm import Session
from models.chapter_history_model import ChapterHistoryModel
from models.chapter_model import ChapterModel
from models.excluded_tag_model import ExcludedTagModel
from models.chapter_favorite_model import ChapterFavoriteModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel
from repositories.services.novel_tag_service import NovelTagService
from repositories.services.tag_service import TagService
from settings import LOCAL_TZ
from shared.enums.site import Site
from sqlalchemy.orm import joinedload


class NovelQueries:
    def __init__(self, session: Session):
        self.session = session
        # タグ名 -> タグID のキャッシュ（初回参照時に全件を一括ロードする）
        self._tag_id_by_name: dict[str, int] | None = None

    def update(
        self,
        source_url: str,
        title: str,
        author: str,
        tags: list[str],
        description: str,
        last_posted_at: datetime,
    ) -> NovelModel | None:
        novel = self.get_nobel_by_source_url(source_url)
        if novel:
            # タグを同期
            self._sync_tags(novel, tags)
            novel.title = title
            novel.author = author
            novel.description = description
            novel.last_posted_at = last_posted_at

        return novel

    def insert(
        self,
        title: str,
        author: str,
        description: str,
        tags: list[str],
        last_posted_at: datetime,
        source_url: str,
        site: str,
    ):
        novel = NovelModel(
            title=title,
            author=author,
            description=description,
            site=site,
            last_posted_at=last_posted_at,
            source_url=source_url,
        )
        self.session.add(novel)
        self.session.flush()
        # タグを同期
        self._sync_tags(novel, tags)
        return novel

    def get_duplicate_index_rows(self) -> Sequence[tuple[int, str, str]]:
        """重複判定用に、削除済みでない全小説（ローカル登録を除く）のID・タイトル・著者を返す"""
        rows = (
            self.session.query(NovelModel.id, NovelModel.title, NovelModel.author)
            .filter(
                NovelModel.deleted == False,  # noqa: E712
                NovelModel.site != Site.LOCAL.value,
            )
            .all()
        )
        return [(row.id, row.title, row.author) for row in rows]

    def set_duplicate_of(self, novel_id: int, duplicate_of_id: int | None) -> None:
        novel = self.session.get(NovelModel, novel_id)
        if novel is not None:
            novel.duplicate_of_id = duplicate_of_id
            self.session.flush()

    def get_nobel_by_source_url(self, source_url: str) -> NovelModel | None:
        return (
            self.session.query(NovelModel).filter(NovelModel.source_url == source_url).one_or_none()
        )

    def get_check_novel_list(self) -> list[NovelModel]:
        novels = (
            self.session.query(NovelModel)
            .filter(
                NovelModel.excluded == False,
                NovelModel.deleted == False,
                NovelModel.completed == False,
                NovelModel.site != Site.KAKUYOMU.value,  # カクヨムは更新対象外（検索結果には残る）
                NovelModel.site != Site.LOCAL.value,  # ローカル（PDF登録）は更新対象外
            )
            # 未チェック・古くチェックした順に処理することで、後回しを防ぐ
            .order_by(NovelModel.last_checked_at.asc(), NovelModel.last_posted_at.desc())
            .all()
        )
        today = datetime.now(LOCAL_TZ).date()
        return [novel for novel in novels if self._is_due_for_check(novel, today)]

    @staticmethod
    def _check_interval_days(last_posted_date: date, today: date) -> int:
        """最終投稿からの経過期間に応じたチェック間隔（日数）"""
        if last_posted_date.year < 2000:
            return 1
        age_days = (today - last_posted_date).days
        if age_days <= 3:
            return 1
        if age_days <= 7:
            return 2
        if age_days <= 90:
            return 3
        if age_days <= 365:
            return 7
        return 30

    @staticmethod
    def _is_due_for_check(novel: NovelModel, today: date) -> bool:
        """最終チェックからの経過日数が間隔以上であればチェック対象とする"""
        if novel.last_checked_at is None:
            return True
        last_checked_date = novel.last_checked_at.astimezone(LOCAL_TZ).date()
        elapsed_days = (today - last_checked_date).days
        last_posted_date = novel.last_posted_at.astimezone(LOCAL_TZ).date()
        return elapsed_days >= NovelQueries._check_interval_days(
            last_posted_date, today
        )

    def exclude_novel(self, novel_id: int) -> None:
        novel = self.session.get(NovelModel, novel_id)
        if novel:
            novel.excluded = True

    def restore_novel(self, novel_id: int) -> None:
        novel = self.session.get(NovelModel, novel_id)
        if novel:
            novel.excluded = False
            # 除外タグに一致する小説の復元では、再除外されないよう
            # タグによる自動除外を恒常的に免除する
            if not novel.tag_exclusion_exempt:
                novel_tag_names = [
                    name
                    for (name,) in self.session.query(TagModel.name)
                    .join(NovelTagModel, NovelTagModel.tag_id == TagModel.id)
                    .filter(NovelTagModel.novel_id == novel_id)
                    .all()
                ]
                excluded_names = [
                    tag.name for tag in self.session.query(ExcludedTagModel).all()
                ]
                if any(
                    excluded_name in tag_name
                    for excluded_name in excluded_names
                    for tag_name in novel_tag_names
                ):
                    novel.tag_exclusion_exempt = True

    def delete_novel(self, novel_id: int) -> None:
        novel = self.session.get(NovelModel, novel_id)
        if novel:
            novel.deleted = True

    def delete_local_novel(self, novel_id: int) -> bool:
        """
        ローカル小説（PDF/MHTML登録分）を関連データごと完全に削除する。

        対象外（存在しない/Web小説）の場合は何もせずFalseを返す。
        タグ定義（tags / novel_favorite_tags）自体は削除しない。
        """
        novel = self.session.get(NovelModel, novel_id)
        if novel is None or novel.site != Site.LOCAL.value:
            return False

        chapter_ids = [
            chapter_id
            for (chapter_id,) in self.session.query(ChapterModel.id)
            .filter(ChapterModel.novel_id == novel_id)
            .all()
        ]
        if chapter_ids:
            self.session.query(ChapterHistoryModel).filter(
                ChapterHistoryModel.chapter_id.in_(chapter_ids)
            ).delete(synchronize_session=False)
            self.session.query(ParagraphModel).filter(
                ParagraphModel.chapter_id.in_(chapter_ids)
            ).delete(synchronize_session=False)
        if chapter_ids:
            self.session.query(ChapterFavoriteModel).filter(
                ChapterFavoriteModel.chapter_id.in_(chapter_ids)
            ).delete(synchronize_session=False)
        self.session.query(ChapterModel).filter(
            ChapterModel.novel_id == novel_id
        ).delete(synchronize_session=False)
        self.session.query(NovelTagModel).filter(
            NovelTagModel.novel_id == novel_id
        ).delete(synchronize_session=False)
        self.session.delete(novel)
        self.session.flush()
        return True

    # タグ処理を共通化したメソッド
    def _sync_tags(self, novel: NovelModel, tags: list[str]):
        """
        小説に紐づけられるタグを同期する
        """
        # 現在のタグを1クエリで取得（タグ名 -> NovelTagModel の辞書）
        current_rows = (
            self.session.query(NovelTagModel, TagModel)
            .join(TagModel, TagModel.id == NovelTagModel.tag_id)
            .filter(NovelTagModel.novel_id == novel.id)
            .all()
        )
        current_tags = {tag.name: novel_tag for novel_tag, tag in current_rows}
        new_tags = []

        tag_service = TagService(self.session)
        novel_tag_service = NovelTagService(self.session)
        for tag_name in tags:
            if tag_name in current_tags:
                # 既存のタグを再利用
                new_tags.append(current_tags[tag_name])
            else:
                # タグのキャッシュからIDを取得し、無ければ新規作成する
                tag_id = self._get_tag_id_by_name(tag_name, tag_service)

                # 新しいタグと小説を関連付ける
                novel_tag = novel_tag_service.insert(novel_id=novel.id, tag_id=tag_id)
                new_tags.append(novel_tag)

        # 削除すべきタグを中間テーブルから削除
        for tag_name, current_tag in current_tags.items():
            if tag_name not in tags:
                self.session.delete(current_tag)

        # novelのtagsを更新
        novel.novel_tags = new_tags  # 中間テーブルを通じて更新されたタグリストをセット

    def _get_tag_id_by_name(self, tag_name: str, tag_service: TagService) -> int:
        """タグ名からIDを取得する。全タグを初回参照時に一括ロードしてキャッシュする"""
        if self._tag_id_by_name is None:
            self._tag_id_by_name = {
                tag.name: tag.id for tag in self.session.query(TagModel).all()
            }

        tag_id = self._tag_id_by_name.get(tag_name)
        if tag_id is None:
            tag_id = tag_service.insert(tag_name).id
            self._tag_id_by_name[tag_name] = tag_id
        return tag_id

    def excluded_novels(self) -> list[NovelModel]:
        return (
            self.session.query(NovelModel)
            .options(
                joinedload(NovelModel.novel_tags).joinedload(
                    NovelTagModel.tag
                )  # タグのリレーションをロード
            )
            .filter(NovelModel.excluded == True)
            .order_by(NovelModel.last_posted_at.desc())
            .all()
        )

    def search_excluded_novels(
        self, keyword: str, limit: int, offset: int
    ) -> tuple[list[NovelModel], int]:
        query = self.session.query(NovelModel).filter(NovelModel.excluded == True)
        if keyword:
            tag_novel_ids = (
                self.session.query(NovelTagModel.novel_id)
                .join(TagModel, TagModel.id == NovelTagModel.tag_id)
                .filter(TagModel.name.like(f"%{keyword}%"))
            )
            query = query.filter(
                or_(
                    NovelModel.title.like(f"%{keyword}%"),
                    NovelModel.author.like(f"%{keyword}%"),
                    NovelModel.description.like(f"%{keyword}%"),
                    NovelModel.id.in_(tag_novel_ids),
                )
            )

        total = query.count()
        novels = (
            query.options(
                joinedload(NovelModel.novel_tags).joinedload(NovelTagModel.tag)
            )
            .order_by(NovelModel.last_posted_at.desc())
            .limit(limit)
            .offset(offset)
            .all()
        )
        return novels, total
