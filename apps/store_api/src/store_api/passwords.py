"""Password hashing with argon2id.

Parameters are OWASP's minimum (19 MiB, 2 passes, 1 lane), not argon2-cffi's default (64 MiB):
store-api runs with a 256 MB memory cap, and a burst of 4 concurrent logins at 64 MiB each would
get it OOM-killed. 19 MiB per guess still makes GPU cracking expensive. Raise it with the cap.
Hashing takes tens of milliseconds of CPU, so it runs in a worker thread, never on the event loop.
"""

import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from starlette.concurrency import run_in_threadpool

_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)

# Login verifies against this when the email is unknown, so "no such user" takes as long as
# "wrong password" and response times don't reveal which emails have accounts.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


async def hash_password(password: str) -> str:
    return await run_in_threadpool(_hasher.hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    def verify() -> bool:
        try:
            return _hasher.verify(password_hash or _DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            return False

    return await run_in_threadpool(verify) and password_hash is not None


def needs_rehash(password_hash: str) -> bool:
    """True when the hash was made with older parameters; login then stores a fresh one."""
    return _hasher.check_needs_rehash(password_hash)
