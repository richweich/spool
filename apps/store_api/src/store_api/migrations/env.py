import asyncio

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from store_api.log import configure_logging
from store_api.settings import Settings

config = context.config

# Settings come from the caller (store_api.migrate) or, for the `alembic` CLI during development,
# from the same STORE_API_* environment variables the app reads. One source for the database URL.
settings: Settings = config.attributes.get("settings") or Settings()  # type: ignore[call-arg]
if "settings" not in config.attributes:
    configure_logging(settings.log_level)

# No models yet. Set this to Base.metadata once they exist, so `alembic revision --autogenerate`
# can diff them against the database.
target_metadata = None


def run_migrations_offline() -> None:
    """Render SQL to stdout (`alembic upgrade head --sql`) without connecting."""
    context.configure(
        url=settings.database_url().render_as_string(hide_password=False),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=target_metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    engine = create_async_engine(settings.database_url(), poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
