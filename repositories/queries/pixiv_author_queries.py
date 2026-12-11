from sqlalchemy import cast, or_, String
from sqlalchemy.orm import Session
from models.pixiv_author_model import PixivAuthorModel


class PixivAuthorQueries:
    def __init__(self, session: Session):
        self.session = session

    def get_all(self, keyword: str = "") -> list[PixivAuthorModel]:
        stmt = self.session.query(PixivAuthorModel)
        if keyword:
            stmt = stmt.filter(
                or_(
                    PixivAuthorModel.name.like(f"%{keyword}%"),
                    cast(PixivAuthorModel.user_id, String).like(f"%{keyword}%"),
                )
            )
        return stmt.order_by(
            PixivAuthorModel.created_at.asc(), PixivAuthorModel.id.asc()
        ).all()

    def get_active(self) -> list[PixivAuthorModel]:
        """検索対象として使う有効な著者だけを返す"""
        return (
            self.session.query(PixivAuthorModel)
            .filter(PixivAuthorModel.enabled == True)  # noqa: E712
            .order_by(PixivAuthorModel.created_at.asc(), PixivAuthorModel.id.asc())
            .all()
        )

    def get_or_create(self, user_id: int, name: str = "") -> PixivAuthorModel:
        """同IDの著者があれば有効化（表示名があれば更新も）して返し、無ければ追加する"""
        author = (
            self.session.query(PixivAuthorModel)
            .filter(PixivAuthorModel.user_id == user_id)
            .one_or_none()
        )
        if author is None:
            author = PixivAuthorModel(user_id=user_id, name=name, enabled=True)
            self.session.add(author)
        else:
            if not author.enabled:
                author.enabled = True
            if name:
                author.name = name
        self.session.flush()
        return author

    def mark_backfilled(self, author_id: int) -> bool:
        author = self.session.get(PixivAuthorModel, author_id)
        if author is None:
            return False
        author.backfilled = True
        self.session.flush()
        return True

    def set_enabled(self, author_id: int, enabled: bool) -> bool:
        author = self.session.get(PixivAuthorModel, author_id)
        if author is None:
            return False
        author.enabled = enabled
        self.session.flush()
        return True

    def delete(self, author_id: int) -> bool:
        author = self.session.get(PixivAuthorModel, author_id)
        if author is None:
            return False
        self.session.delete(author)
        self.session.flush()
        return True
