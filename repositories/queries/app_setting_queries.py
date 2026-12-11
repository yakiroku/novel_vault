from sqlalchemy.orm import Session
from models.app_setting_model import AppSettingModel


class AppSettingQueries:
    def __init__(self, session: Session):
        self.session = session

    def get_all(self) -> dict[str, str]:
        rows = self.session.query(AppSettingModel).all()
        return {row.key: row.value for row in rows}

    def set_many(self, values: dict[str, str]) -> None:
        for key, value in values.items():
            row = (
                self.session.query(AppSettingModel)
                .filter(AppSettingModel.key == key)
                .one_or_none()
            )
            if row is None:
                self.session.add(AppSettingModel(key=key, value=value))
            else:
                row.value = value
        self.session.flush()
