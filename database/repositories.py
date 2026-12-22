from sqlalchemy import select
from core.config_manager import Settings
from database.models import Setting


def settings(session, config) -> Settings:
    row = session.get(Setting, "runtime")
    return Settings.model_validate({**config.defaults.model_dump(), **(row.value if row else {})})


def rows(session, model, *conditions, limit=200):
    return session.scalars(select(model).where(*conditions).order_by(model.id.desc()).limit(limit)).all()


def record(row):
    return {entry.key: getattr(row, entry.key) for entry in row.__table__.columns}
