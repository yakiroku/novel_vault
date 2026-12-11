from sqlalchemy.orm import Session

from models.excluded_tag_model import ExcludedTagModel
from repositories.queries.excluded_tag_queries import ExcludedTagQueries


class ExcludedTagService:
    def __init__(self, session: Session):
        self.session = session
        self.query = ExcludedTagQueries(session)

    def get_all(self) -> list[ExcludedTagModel]:
        return self.query.get_all()

    def add(self, name: str) -> ExcludedTagModel:
        """除外タグを追加する（同名が既にあればそのまま返す）"""
        return self.query.get_or_create(name.strip())

    def delete(self, tag_id: int) -> bool:
        """除外タグを削除する。除外済みの小説は自動では復元しない。"""
        return self.query.delete(tag_id)

    @staticmethod
    def find_matching_tag(
        tag_names: list[str], excluded_tags: list[ExcludedTagModel]
    ) -> tuple[str, str] | None:
        """
        小説のタグと除外タグの部分一致を探す。

        一致した（小説側タグ名, 除外タグ名）の組を返し、無ければNoneを返す。
        判定順は除外タグの登録順を優先する。
        """
        for excluded_tag in excluded_tags:
            for tag_name in tag_names:
                if excluded_tag.name in tag_name:
                    return tag_name, excluded_tag.name
        return None
