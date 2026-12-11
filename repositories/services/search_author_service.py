from sqlalchemy.orm import Session

from models.search_author_model import SearchAuthorModel
from repositories.queries.search_author_queries import SearchAuthorQueries


class SearchAuthorService:
    def __init__(self, session: Session):
        self.session = session
        self.query = SearchAuthorQueries(session)

    def get_all(self, keyword: str = "") -> list[SearchAuthorModel]:
        return self.query.get_all(keyword)

    def get_active(self) -> list[SearchAuthorModel]:
        return self.query.get_active()

    def get_by_name(self, name: str) -> SearchAuthorModel | None:
        return self.query.get_by_name(name)

    def add(self, name: str) -> SearchAuthorModel:
        """検索著者を追加する（停止中の同名著者があれば再開する）"""
        return self.query.get_or_create(name.strip())

    def mark_backfilled(self, author_id: int) -> bool:
        return self.query.mark_backfilled(author_id)

    def set_enabled(self, author_id: int, enabled: bool) -> bool:
        return self.query.set_enabled(author_id, enabled)

    def delete(self, author_id: int) -> bool:
        return self.query.delete(author_id)
