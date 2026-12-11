from sqlalchemy.orm import Session
from models.search_tag_model import SearchTagModel


class SearchTagQueries:
    def __init__(self, session: Session):
        self.session = session

    def get_all(self, keyword: str = "") -> list[SearchTagModel]:
        stmt = self.session.query(SearchTagModel)
        if keyword:
            stmt = stmt.filter(SearchTagModel.name.like(f"%{keyword}%"))
        return stmt.order_by(
            SearchTagModel.created_at.asc(), SearchTagModel.id.asc()
        ).all()

    def get_active(self) -> list[SearchTagModel]:
        """検索対象として使う有効なタグだけを返す"""
        return (
            self.session.query(SearchTagModel)
            .filter(SearchTagModel.enabled == True)  # noqa: E712
            .order_by(SearchTagModel.created_at.asc(), SearchTagModel.id.asc())
            .all()
        )

    def get_or_create(self, name: str) -> SearchTagModel:
        """同名タグがあれば有効化して返し、無ければ追加する"""
        tag = (
            self.session.query(SearchTagModel)
            .filter(SearchTagModel.name == name)
            .one_or_none()
        )
        if tag is None:
            tag = SearchTagModel(name=name, enabled=True)
            self.session.add(tag)
        elif not tag.enabled:
            tag.enabled = True
        self.session.flush()
        return tag

    def set_enabled(self, tag_id: int, enabled: bool) -> bool:
        tag = self.session.get(SearchTagModel, tag_id)
        if tag is None:
            return False
        tag.enabled = enabled
        self.session.flush()
        return True

    def delete(self, tag_id: int) -> bool:
        tag = self.session.get(SearchTagModel, tag_id)
        if tag is None:
            return False
        self.session.delete(tag)
        self.session.flush()
        return True
