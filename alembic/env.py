from logging.config import fileConfig

from pgvector.sqlalchemy import Vector
from sqlalchemy import create_engine, pool
from sqlmodel import SQLModel

from alembic import context

# Same URL logic as the app (DATABASE_URL from .env, SQLite fallback), so the
# migrations always run against the database the app actually uses.
from backend.db.database import DATABASE_URL, IS_SQLITE
import backend.db.models  # noqa: F401  registers the tables on SQLModel.metadata

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = SQLModel.metadata


def compare_type(context, inspected_column, metadata_column, inspected_type, metadata_type):
    # SQLite has no vector type and reports VECTOR(384) as a number. Skip only that case;
    # None means "use Alembic's normal comparison".
    if IS_SQLITE and isinstance(metadata_type, Vector):
        return False
    return None


def run_migrations_offline() -> None:
    """Print the SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(
        url=DATABASE_URL,
        target_metadata=target_metadata,
        compare_type=compare_type,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=IS_SQLITE,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = create_engine(DATABASE_URL, poolclass=pool.NullPool)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=compare_type,
            # SQLite cannot ALTER most things; batch mode rebuilds the table instead.
            render_as_batch=IS_SQLITE,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
