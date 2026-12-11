from sqlalchemy.orm import Session

from models.search_tag_model import SearchTagModel
from repositories.queries.search_tag_queries import SearchTagQueries


class SearchTagService:
    def __init__(self, session: Session):
        self.session = session
        self.query = SearchTagQueries(session)

    def get_all(self, keyword: str = "") -> list[SearchTagModel]:
        return self.query.get_all(keyword)

    def get_active(self) -> list[SearchTagModel]:
        return self.query.get_active()

    def add(self, name: str) -> SearchTagModel:
        """検索タグを追加する（停止中の同名タグがあれば再開する）"""
        return self.query.get_or_create(name.strip())

    def set_enabled(self, tag_id: int, enabled: bool) -> bool:
        return self.query.set_enabled(tag_id, enabled)

    def delete(self, tag_id: int) -> bool:
        return self.query.delete(tag_id)
