from datetime import datetime

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from util.text_normalize import term_variants

from models.chapter_model import ChapterModel
from models.novel_favorite_model import NovelFavoriteModel
from models.novel_favorite_tag_model import NovelFavoriteTagModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel


class NovelFavoriteQueries:
    """小説のお気に入り（DBへの問い合わせ）"""

    DEFAULT_TAG_NAME = "お気に入り"

    def __init__(self, session: Session):
        self.session = session

    def get_or_create_tag(self, name: str) -> NovelFavoriteTagModel:
        tag = (
            self.session.query(NovelFavoriteTagModel)
            .filter(NovelFavoriteTagModel.name == name)
            .one_or_none()
        )
        if tag is None:
            tag = NovelFavoriteTagModel(name=name)
            self.session.add(tag)
            self.session.flush()
        return tag

    def list_tags_with_counts(self) -> list[tuple[str, int]]:
        """利用中の（お気に入り登録がある）タグ一覧を件数つきで返す"""
        rows = self.session.execute(
            select(NovelFavoriteTagModel.name, func.count(NovelFavoriteModel.id))
            .join(
                NovelFavoriteModel,
                NovelFavoriteModel.favorite_tag_id == NovelFavoriteTagModel.id,
            )
            .group_by(NovelFavoriteTagModel.name)
            .order_by(func.count(NovelFavoriteModel.id).desc(), NovelFavoriteTagModel.name.asc())
        ).all()
        return [(name, count) for name, count in rows]

    def list_all_tag_names(self) -> list[str]:
        return list(
            self.session.execute(
                select(NovelFavoriteTagModel.name).order_by(NovelFavoriteTagModel.name.asc())
            )
            .scalars()
            .all()
        )

    def get_tags_by_novel_ids(self, novel_ids) -> dict[int, set[str]]:
        if not novel_ids:
            return {}
        rows = self.session.execute(
            select(NovelFavoriteModel.novel_id, NovelFavoriteTagModel.name)
            .join(
                NovelFavoriteTagModel,
                NovelFavoriteTagModel.id == NovelFavoriteModel.favorite_tag_id,
            )
            .filter(NovelFavoriteModel.novel_id.in_(novel_ids))
        ).fetchall()
        result: dict[int, set[str]] = {}
        for novel_id, name in rows:
            result.setdefault(novel_id, set()).add(name)
        return result

    def get_novel_tags_by_novel_ids(self, novel_ids) -> dict[int, set[str]]:
        """小説自身のタグ（お気に入りタグとは別）をまとめて取得する"""
        if not novel_ids:
            return {}
        rows = self.session.execute(
            select(NovelTagModel.novel_id, TagModel.name)
            .join(TagModel, TagModel.id == NovelTagModel.tag_id)
            .filter(NovelTagModel.novel_id.in_(novel_ids))
        ).fetchall()
        result: dict[int, set[str]] = {}
        for novel_id, name in rows:
            result.setdefault(novel_id, set()).add(name)
        return result

    def get_chapter_counts_by_novel_ids(self, novel_ids) -> dict[int, int]:
        if not novel_ids:
            return {}
        rows = self.session.execute(
            select(ChapterModel.novel_id, func.count(ChapterModel.id))
            .filter(ChapterModel.novel_id.in_(novel_ids))
            .group_by(ChapterModel.novel_id)
        ).fetchall()
        return {novel_id: count for novel_id, count in rows}

    def is_favorited(self, novel_id: int) -> bool:
        return (
            self.session.query(NovelFavoriteModel.id)
            .filter(NovelFavoriteModel.novel_id == novel_id)
            .first()
            is not None
        )

    def add_default_favorite(self, novel_id: int) -> None:
        if not self.is_favorited(novel_id):
            self.set_favorite_tags(novel_id, [self.DEFAULT_TAG_NAME])

    def remove_favorite(self, novel_id: int) -> None:
        self.session.query(NovelFavoriteModel).filter(
            NovelFavoriteModel.novel_id == novel_id
        ).delete()
        self.session.flush()

    def set_favorite_tags(self, novel_id: int, tag_names: list[str]) -> None:
        """小説のお気に入りタグ集合を指定どおりに同期する（空なら解除）"""
        desired: list[str] = []
        for name in tag_names:
            name = name.strip()
            if name and name not in desired:
                desired.append(name)

        existing = {
            row.favorite_tag.name: row
            for row in self.session.query(NovelFavoriteModel)
            .join(
                NovelFavoriteTagModel,
                NovelFavoriteTagModel.id == NovelFavoriteModel.favorite_tag_id,
            )
            .filter(NovelFavoriteModel.novel_id == novel_id)
            .all()
        }

        for name, row in existing.items():
            if name not in desired:
                self.session.delete(row)

        for name in desired:
            if name not in existing:
                tag = self.get_or_create_tag(name)
                self.session.add(
                    NovelFavoriteModel(novel_id=novel_id, favorite_tag_id=tag.id)
                )
        self.session.flush()

    def list_favorites(
        self,
        terms: list[str],
        match_mode: str,
        tag_names: list[str],
        sort_order: str,
        page: int,
        per_page: int,
    ) -> tuple[list[tuple[NovelModel, datetime]], int]:
        """お気に入り小説の一覧（タグAND条件・キーワード・ソート・ページング付き）"""
        favorited_at = func.min(NovelFavoriteModel.created_at).label("favorited_at")
        stmt = (
            select(NovelModel, favorited_at)
            .join(NovelFavoriteModel, NovelFavoriteModel.novel_id == NovelModel.id)
            .filter(NovelModel.excluded == False)  # noqa: E712
            .group_by(NovelModel.id)
        )

        if tag_names:
            stmt = (
                stmt.join(
                    NovelFavoriteTagModel,
                    NovelFavoriteTagModel.id == NovelFavoriteModel.favorite_tag_id,
                )
                .filter(NovelFavoriteTagModel.name.in_(tag_names))
                .having(func.count(distinct(NovelFavoriteTagModel.name)) == len(set(tag_names)))
            )

        if terms:
            term_conditions = []
            for term in terms:
                likes = [f"%{variant}%" for variant in term_variants(term)]
                chapter_title_exists = (
                    select(1)
                    .select_from(ChapterModel)
                    .where(
                        ChapterModel.novel_id == NovelModel.id,
                        or_(*(ChapterModel.title.like(like) for like in likes)),
                    )
                    .exists()
                )
                body_exists = (
                    select(1)
                    .select_from(ParagraphModel)
                    .join(ChapterModel, ParagraphModel.chapter_id == ChapterModel.id)
                    .where(
                        ChapterModel.novel_id == NovelModel.id,
                        or_(*(ParagraphModel.content.like(like) for like in likes)),
                    )
                    .exists()
                )
                term_conditions.append(
                    or_(
                        *(NovelModel.title.like(like) for like in likes),
                        *(NovelModel.author.like(like) for like in likes),
                        chapter_title_exists,
                        body_exists,
                    )
                )
            stmt = stmt.filter(
                or_(*term_conditions) if match_mode == "or" else and_(*term_conditions)
            )

        total = (
            self.session.execute(select(func.count()).select_from(stmt.subquery())).scalar()
            or 0
        )

        if sort_order == "fav_asc":
            order_by = (favorited_at.asc(), NovelModel.id.asc())
        elif sort_order == "posted_desc":
            order_by = (NovelModel.last_posted_at.desc(), NovelModel.id.desc())
        elif sort_order == "title_asc":
            order_by = (NovelModel.title.asc(), NovelModel.id.asc())
        else:  # fav_desc（デフォルト）
            order_by = (favorited_at.desc(), NovelModel.id.desc())

        rows = (
            self.session.execute(
                stmt.order_by(*order_by).limit(per_page).offset((page - 1) * per_page)
            )
            .all()
        )
        return [(novel, favorited_at_value) for novel, favorited_at_value in rows], total
