from datetime import datetime

from sqlalchemy import and_, distinct, func, or_, select
from sqlalchemy.orm import Session

from util.text_normalize import term_variants

from models.chapter_favorite_model import ChapterFavoriteModel
from models.chapter_favorite_tag_model import ChapterFavoriteTagModel
from models.chapter_model import ChapterModel
from models.novel_model import NovelModel
from models.novel_tag_model import NovelTagModel
from models.paragraph_model import ParagraphModel
from models.tag_model import TagModel


class NovelFavoriteQueries:
    """章のお気に入り（DBへの問い合わせ）"""

    DEFAULT_TAG_NAME = "お気に入り"

    def __init__(self, session: Session):
        self.session = session

    def get_or_create_chapter_tag(self, name: str) -> ChapterFavoriteTagModel:
        tag = (
            self.session.query(ChapterFavoriteTagModel)
            .filter(ChapterFavoriteTagModel.name == name)
            .one_or_none()
        )
        if tag is None:
            tag = ChapterFavoriteTagModel(name=name)
            self.session.add(tag)
            self.session.flush()
        return tag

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


    # --- 章単位のお気に入り ---

    def list_chapter_tags_with_counts(self) -> list[tuple[str, int]]:
        rows = self.session.execute(
            select(ChapterFavoriteTagModel.name, func.count(ChapterFavoriteModel.id))
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.favorite_tag_id == ChapterFavoriteTagModel.id,
            )
            .group_by(ChapterFavoriteTagModel.name)
            .order_by(
                func.count(ChapterFavoriteModel.id).desc(),
                ChapterFavoriteTagModel.name.asc(),
            )
        ).all()
        return [(name, count) for name, count in rows]

    def list_chapter_tags_with_novel_counts(self) -> list[tuple[str, int]]:
        rows = self.session.execute(
            select(
                ChapterFavoriteTagModel.name,
                func.count(distinct(ChapterModel.novel_id)),
            )
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.favorite_tag_id == ChapterFavoriteTagModel.id,
            )
            .join(ChapterModel, ChapterModel.id == ChapterFavoriteModel.chapter_id)
            .group_by(ChapterFavoriteTagModel.name)
            .order_by(
                func.count(distinct(ChapterModel.novel_id)).desc(),
                ChapterFavoriteTagModel.name.asc(),
            )
        ).all()
        return [(name, count) for name, count in rows]

    def list_chapter_favorite_authors_with_counts(self) -> list[tuple[str, int]]:
        """章をお気に入り登録した著者と、その件数（章単位）を返す"""
        rows = self.session.execute(
            select(NovelModel.author, func.count(ChapterFavoriteModel.id))
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
            .filter(NovelModel.author != "")
            .group_by(NovelModel.author)
            .order_by(
                func.count(ChapterFavoriteModel.id).desc(),
                NovelModel.author.asc(),
            )
        ).all()
        return [(author, count) for author, count in rows]

    def list_novel_favorite_authors_with_counts(self) -> list[tuple[str, int]]:
        """章をお気に入り登録した著者と、その件数（小説単位）を返す"""
        rows = self.session.execute(
            select(
                NovelModel.author,
                func.count(distinct(NovelModel.id)),
            )
            .join(ChapterModel, ChapterModel.novel_id == NovelModel.id)
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .filter(NovelModel.author != "")
            .group_by(NovelModel.author)
            .order_by(
                func.count(distinct(NovelModel.id)).desc(),
                NovelModel.author.asc(),
            )
        ).all()
        return [(author, count) for author, count in rows]

    def get_tags_by_chapter_ids(self, chapter_ids) -> dict[int, set[str]]:
        if not chapter_ids:
            return {}
        rows = self.session.execute(
            select(ChapterFavoriteModel.chapter_id, ChapterFavoriteTagModel.name)
            .join(
                ChapterFavoriteTagModel,
                ChapterFavoriteTagModel.id == ChapterFavoriteModel.favorite_tag_id,
            )
            .filter(ChapterFavoriteModel.chapter_id.in_(chapter_ids))
        ).fetchall()
        result: dict[int, set[str]] = {}
        for chapter_id, name in rows:
            result.setdefault(chapter_id, set()).add(name)
        return result

    def get_chapter_tags_by_novel_ids(self, novel_ids) -> dict[int, set[str]]:
        if not novel_ids:
            return {}
        rows = self.session.execute(
            select(ChapterModel.novel_id, ChapterFavoriteTagModel.name)
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .join(
                ChapterFavoriteTagModel,
                ChapterFavoriteTagModel.id == ChapterFavoriteModel.favorite_tag_id,
            )
            .filter(ChapterModel.novel_id.in_(novel_ids))
        ).fetchall()
        result: dict[int, set[str]] = {}
        for novel_id, name in rows:
            result.setdefault(novel_id, set()).add(name)
        return result

    def get_favorited_chapter_counts_by_novel_ids(
        self, novel_ids
    ) -> dict[int, int]:
        if not novel_ids:
            return {}
        rows = self.session.execute(
            select(ChapterModel.novel_id, func.count(distinct(ChapterFavoriteModel.chapter_id)))
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .filter(ChapterModel.novel_id.in_(novel_ids))
            .group_by(ChapterModel.novel_id)
        ).all()
        return {novel_id: count for novel_id, count in rows}

    def is_chapter_favorited(self, chapter_id: int) -> bool:
        return (
            self.session.query(ChapterFavoriteModel.id)
            .filter(ChapterFavoriteModel.chapter_id == chapter_id)
            .first()
            is not None
        )

    def set_chapter_favorite_tags(self, chapter_id: int, tag_names: list[str]) -> None:
        """章のお気に入りタグ集合を指定どおりに同期する（空なら解除）"""
        desired: list[str] = []
        for name in tag_names:
            name = name.strip()
            if name and name not in desired:
                desired.append(name)

        existing = {
            row.favorite_tag.name: row
            for row in self.session.query(ChapterFavoriteModel)
            .join(
                ChapterFavoriteTagModel,
                ChapterFavoriteTagModel.id == ChapterFavoriteModel.favorite_tag_id,
            )
            .filter(ChapterFavoriteModel.chapter_id == chapter_id)
            .all()
        }

        for name, row in existing.items():
            if name not in desired:
                self.session.delete(row)

        for name in desired:
            if name not in existing:
                tag = self.get_or_create_chapter_tag(name)
                self.session.add(
                    ChapterFavoriteModel(
                        chapter_id=chapter_id, favorite_tag_id=tag.id
                    )
                )
        self.session.flush()

    def remove_chapter_favorites_for_novel(self, novel_id: int) -> None:
        chapter_ids = select(ChapterModel.id).where(
            ChapterModel.novel_id == novel_id
        )
        self.session.query(ChapterFavoriteModel).filter(
            ChapterFavoriteModel.chapter_id.in_(chapter_ids)
        ).delete(synchronize_session=False)
        self.session.flush()

    def get_first_paragraphs_by_chapter_ids(
        self, chapter_ids
    ) -> dict[int, str]:
        if not chapter_ids:
            return {}
        first_paragraph_subquery = (
            select(
                ParagraphModel.chapter_id.label("chapter_id"),
                func.min(ParagraphModel.id).label("min_id"),
            )
            .filter(ParagraphModel.chapter_id.in_(chapter_ids))
            .group_by(ParagraphModel.chapter_id)
            .subquery()
        )
        rows = self.session.execute(
            select(ParagraphModel.chapter_id, ParagraphModel.content).join(
                first_paragraph_subquery,
                ParagraphModel.id == first_paragraph_subquery.c.min_id,
            )
        ).all()
        return {chapter_id: content for chapter_id, content in rows}

    def list_chapter_favorites(
        self,
        terms: list[str],
        match_mode: str,
        tag_names: list[str],
        sort_order: str,
        page: int,
        per_page: int,
        novel_id: int | None = None,
        author_filter: str = "",
    ) -> tuple[list[tuple[ChapterModel, NovelModel, datetime]], int]:
        """章単位のお気に入りの一覧（タグAND条件・キーワード・ソート・ページング付き）"""
        favorited_at = func.max(ChapterFavoriteModel.created_at).label("favorited_at")
        stmt = (
            select(ChapterModel, NovelModel, favorited_at)
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .join(NovelModel, NovelModel.id == ChapterModel.novel_id)
            .filter(NovelModel.excluded == False)  # noqa: E712
            .group_by(ChapterModel.id, NovelModel.id)
        )
        if novel_id is not None:
            stmt = stmt.filter(ChapterModel.novel_id == novel_id)
        if author_filter:
            stmt = stmt.filter(NovelModel.author.like(f"%{author_filter}%"))

        if tag_names:
            stmt = (
                stmt.join(
                    ChapterFavoriteTagModel,
                    ChapterFavoriteTagModel.id == ChapterFavoriteModel.favorite_tag_id,
                )
                .filter(ChapterFavoriteTagModel.name.in_(tag_names))
                .having(
                    func.count(distinct(ChapterFavoriteTagModel.name))
                    == len(set(tag_names))
                )
            )

        if terms:
            term_conditions = []
            for term in terms:
                likes = [f"%{variant}%" for variant in term_variants(term)]
                body_exists = (
                    select(1)
                    .select_from(ParagraphModel)
                    .where(
                        ParagraphModel.chapter_id == ChapterModel.id,
                        or_(*(ParagraphModel.content.like(like) for like in likes)),
                    )
                    .exists()
                )
                term_conditions.append(
                    or_(
                        *(NovelModel.title.like(like) for like in likes),
                        *(NovelModel.author.like(like) for like in likes),
                        *(ChapterModel.title.like(like) for like in likes),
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
            order_by = (favorited_at.asc(), ChapterModel.id.asc())
        elif sort_order == "posted_desc":
            order_by = (ChapterModel.posted_at.desc(), ChapterModel.id.desc())
        elif sort_order == "title_asc":
            order_by = (
                NovelModel.title.asc(),
                ChapterModel.posted_at.asc(),
                ChapterModel.id.asc(),
            )
        else:
            order_by = (favorited_at.desc(), ChapterModel.id.desc())

        rows = (
            self.session.execute(
                stmt.order_by(*order_by).limit(per_page).offset((page - 1) * per_page)
            )
            .all()
        )
        return [
            (chapter, novel, favorited_at_value)
            for chapter, novel, favorited_at_value in rows
        ], total

    def list_novels_from_chapter_favorites(
        self,
        terms: list[str],
        match_mode: str,
        tag_names: list[str],
        sort_order: str,
        page: int,
        per_page: int,
        author_filter: str = "",
    ) -> tuple[list[tuple[NovelModel, datetime]], int]:
        """章単位のお気に入りを持つ小説の一覧（作品タブ用）"""
        favorited_at = func.max(ChapterFavoriteModel.created_at).label("favorited_at")
        stmt = (
            select(NovelModel, favorited_at)
            .join(ChapterModel, ChapterModel.novel_id == NovelModel.id)
            .join(
                ChapterFavoriteModel,
                ChapterFavoriteModel.chapter_id == ChapterModel.id,
            )
            .filter(NovelModel.excluded == False)  # noqa: E712
            .group_by(NovelModel.id)
        )
        if author_filter:
            stmt = stmt.filter(NovelModel.author.like(f"%{author_filter}%"))

        if tag_names:
            stmt = (
                stmt.join(
                    ChapterFavoriteTagModel,
                    ChapterFavoriteTagModel.id == ChapterFavoriteModel.favorite_tag_id,
                )
                .filter(ChapterFavoriteTagModel.name.in_(tag_names))
                .having(
                    func.count(distinct(ChapterFavoriteTagModel.name))
                    == len(set(tag_names))
                )
            )

        if terms:
            term_conditions = []
            for term in terms:
                likes = [f"%{variant}%" for variant in term_variants(term)]
                favorited_chapter_exists = (
                    select(1)
                    .select_from(ChapterFavoriteModel)
                    .join(
                        ChapterModel,
                        ChapterModel.id == ChapterFavoriteModel.chapter_id,
                    )
                    .join(
                        ParagraphModel,
                        ParagraphModel.chapter_id == ChapterModel.id,
                    )
                    .where(
                        ChapterModel.novel_id == NovelModel.id,
                        or_(
                            *(ChapterModel.title.like(like) for like in likes),
                            *(ParagraphModel.content.like(like) for like in likes),
                        ),
                    )
                    .exists()
                )
                term_conditions.append(
                    or_(
                        *(NovelModel.title.like(like) for like in likes),
                        *(NovelModel.author.like(like) for like in likes),
                        favorited_chapter_exists,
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
        else:
            order_by = (favorited_at.desc(), NovelModel.id.desc())

        rows = (
            self.session.execute(
                stmt.order_by(*order_by).limit(per_page).offset((page - 1) * per_page)
            )
            .all()
        )
        return [(novel, favorited_at_value) for novel, favorited_at_value in rows], total
