from sqlalchemy.orm import Session

from repositories.queries.novel_favorite_queries import NovelFavoriteQueries


class NovelFavoriteService:
    """小説のお気に入り登録・一覧取得"""

    def __init__(self, session: Session):
        self.session = session
        self.query = NovelFavoriteQueries(session)

    def toggle(self, novel_id: int, tag_names: list[str] | None = None) -> bool:
        """お気に入りの有無を切り替え、切り替え後の状態（登録済みか）を返す。

        登録時は既定タグに、指定されたタグ（検索キーワードなど）を加えて付ける。
        """
        if self.query.is_favorited(novel_id):
            self.query.remove_favorite(novel_id)
            return False
        tags = [self.query.DEFAULT_TAG_NAME]
        for name in tag_names or []:
            name = name.strip()
            if name and name not in tags and len(tags) < 10:
                tags.append(name)
        self.query.set_favorite_tags(novel_id, tags)
        return True

    def set_tags(self, novel_id: int, tag_names: list[str]) -> None:
        """お気に入りタグの集合を指定どおりに同期する（空なら解除）"""
        self.query.set_favorite_tags(novel_id, tag_names)

    def get_tags_by_novel_ids(self, novel_ids) -> dict[int, set[str]]:
        return self.query.get_tags_by_novel_ids(novel_ids)

    def list_tags_with_counts(self) -> list[tuple[str, int]]:
        return self.query.list_tags_with_counts()

    def list_all_tag_names(self) -> list[str]:
        return self.query.list_all_tag_names()

    def list_favorites(
        self,
        terms: list[str],
        match_mode: str,
        tag_names: list[str],
        sort_order: str,
        page: int,
        per_page: int,
    ) -> tuple[list[dict], int]:
        """お気に入り一覧用の表示データと総件数を返す"""
        rows, total = self.query.list_favorites(
            terms, match_mode, tag_names, sort_order, page, per_page
        )
        novel_ids = [novel.id for novel, _ in rows]
        favorite_tags = self.query.get_tags_by_novel_ids(novel_ids)
        novel_tags = self.query.get_novel_tags_by_novel_ids(novel_ids)
        chapter_counts = self.query.get_chapter_counts_by_novel_ids(novel_ids)

        results = [
            {
                "novel_id": novel.id,
                "title": novel.title,
                "author": novel.author,
                "tags": sorted(novel_tags.get(novel.id, [])),
                "favorite_tags": sorted(favorite_tags.get(novel.id, [])),
                "favorited_at": favorited_at,
                "last_posted_at": novel.last_posted_at,
                "chapter_count": chapter_counts.get(novel.id, 0),
            }
            for novel, favorited_at in rows
        ]
        return results, total
