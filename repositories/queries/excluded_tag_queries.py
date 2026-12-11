from sqlalchemy.orm import Session
from models.excluded_tag_model import ExcludedTagModel


class ExcludedTagQueries:
    def __init__(self, session: Session):
        self.session = session

    def get_all(self) -> list[ExcludedTagModel]:
        return (
            self.session.query(ExcludedTagModel)
            .order_by(ExcludedTagModel.created_at.asc(), ExcludedTagModel.id.asc())
            .all()
        )

    def get_or_create(self, name: str) -> ExcludedTagModel:
        tag = (
            self.session.query(ExcludedTagModel)
            .filter(ExcludedTagModel.name == name)
            .one_or_none()
        )
        if tag is None:
            tag = ExcludedTagModel(name=name)
            self.session.add(tag)
            self.session.flush()
        return tag

    def delete(self, tag_id: int) -> bool:
        tag = self.session.get(ExcludedTagModel, tag_id)
        if tag is None:
            return False
        self.session.delete(tag)
        self.session.flush()
        return True
