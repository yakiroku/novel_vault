from sqlalchemy.orm import Session
from models.search_author_model import SearchAuthorModel


class SearchAuthorQueries:
    def __init__(self, session: Session):
        self.session = session

    def get_all(self, keyword: str = "") -> list[SearchAuthorModel]:
        stmt = self.session.query(SearchAuthorModel)
        if keyword:
            stmt = stmt.filter(SearchAuthorModel.name.like(f"%{keyword}%"))
        return stmt.order_by(
            SearchAuthorModel.created_at.asc(), SearchAuthorModel.id.asc()
        ).all()

    def get_active(self) -> list[SearchAuthorModel]:
        """検索対象として使う有効な著者だけを返す"""
        return (
            self.session.query(SearchAuthorModel)
            .filter(SearchAuthorModel.enabled == True)  # noqa: E712
            .order_by(SearchAuthorModel.created_at.asc(), SearchAuthorModel.id.asc())
            .all()
        )

    def get_by_name(self, name: str) -> SearchAuthorModel | None:
        return self.session.query(SearchAuthorModel).filter_by(name=name).one_or_none()

    def get_or_create(self, name: str) -> SearchAuthorModel:
        """同名の著者があれば有効化して返し、無ければ追加する"""
        author = self.get_by_name(name)
        if author is None:
            author = SearchAuthorModel(name=name, enabled=True)
            self.session.add(author)
        elif not author.enabled:
            author.enabled = True
        self.session.flush()
        return author

    def mark_backfilled(self, author_id: int) -> bool:
        author = self.session.get(SearchAuthorModel, author_id)
        if author is None:
            return False
        author.backfilled = True
        self.session.flush()
        return True

    def set_enabled(self, author_id: int, enabled: bool) -> bool:
        author = self.session.get(SearchAuthorModel, author_id)
        if author is None:
            return False
        author.enabled = enabled
        self.session.flush()
        return True

    def delete(self, author_id: int) -> bool:
        author = self.session.get(SearchAuthorModel, author_id)
        if author is None:
            return False
        self.session.delete(author)
        self.session.flush()
        return True
