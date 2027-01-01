"""`store-api-make-admin EMAIL`: give an existing account the admin role. A command and not an
endpoint, so becoming an admin takes access to the database, not a bug in the API."""

import asyncio
import sys

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from store_api.auth import normalize_email
from store_api.db import create_engine, create_sessionmaker
from store_api.models import User
from store_api.settings import Settings


async def make_admin(db: AsyncSession, email: str) -> bool:
    """Whether there is such an account."""
    found = await db.scalar(
        update(User)
        .where(User.email == normalize_email(email))
        .values(role="admin")
        .returning(User.id)
    )
    await db.commit()
    return found is not None


async def _main(settings: Settings, email: str) -> bool:
    engine = create_engine(settings)
    try:
        async with create_sessionmaker(engine, settings)() as db:
            return await make_admin(db, email)
    finally:
        await engine.dispose()


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: store-api-make-admin EMAIL")
    if not asyncio.run(_main(Settings(), sys.argv[1])):  # type: ignore[call-arg]  # from env
        sys.exit("No account with that email. Sign up in the store first.")
    print("Done: this account is an admin now.")
