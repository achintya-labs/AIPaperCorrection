from alembic import context

import app.models  # noqa: F401  (register tables on Base.metadata)
from app.db import Base, engine

target_metadata = Base.metadata


def include_object(obj, name, type_, reflected, compare_to):
    """Procrastinate's queue tables (migration 0013) are not ours to compare with the models."""
    return not (type_ == "table" and reflected and name is not None and name.startswith("procrastinate_"))


def run_migrations_online() -> None:
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            render_as_batch=connection.dialect.name == "sqlite",  # SQLite can't ALTER most things in place
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations_online()
