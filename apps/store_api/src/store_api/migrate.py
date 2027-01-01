"""Alembic entry points. Migrations ship inside the package, so the image needs no alembic.ini.

`store-api-migrate` upgrades the database to the newest revision. It runs as its own one-shot
container before the API starts, so API replicas never race each other on a migration.
"""

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

from payguard.common.logging import configure_logging
from store_api.settings import Settings


def alembic_config(settings: Settings) -> Config:
    config = Config(attributes={"settings": settings})
    config.set_main_option("script_location", "store_api:migrations")
    return config


def head_revision(settings: Settings) -> str | None:
    """The revision the database must be at for this build of the code."""
    return ScriptDirectory.from_config(alembic_config(settings)).get_current_head()


def upgrade(settings: Settings) -> None:
    command.upgrade(alembic_config(settings), "head")


def downgrade_to_base(settings: Settings) -> None:
    """Undo every migration. For tests and local resets only; never run against real data."""
    command.downgrade(alembic_config(settings), "base")


def main() -> None:
    settings = Settings()  # type: ignore[call-arg]  # required fields come from the environment
    configure_logging(settings.log_level)
    upgrade(settings)
