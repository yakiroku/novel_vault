from sqlalchemy.orm import Session

from models.pixiv_author_model import PixivAuthorModel
from repositories.queries.pixiv_author_queries import PixivAuthorQueries


class PixivAuthorService:
    def __init__(self, session: Session):
        self.session = session
        self.query = PixivAuthorQueries(session)

    def get_all(self, keyword: str = "") -> list[PixivAuthorModel]:
        return self.query.get_all(keyword)

    def get_active(self) -> list[PixivAuthorModel]:
        return self.query.get_active()

    def add(self, user_id: int, name: str = "") -> PixivAuthorModel:
        """pixiv著者をIDで追加する（停止中の同ID著者があれば再開する）"""
        return self.query.get_or_create(user_id, name.strip())

    def mark_backfilled(self, author_id: int) -> bool:
        return self.query.mark_backfilled(author_id)

    def set_enabled(self, author_id: int, enabled: bool) -> bool:
        return self.query.set_enabled(author_id, enabled)

    def delete(self, author_id: int) -> bool:
        return self.query.delete(author_id)
