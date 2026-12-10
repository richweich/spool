"""Random cookie tokens (device ID, guest cart). Only their SHA-256 is stored (hashing.py)."""

import re
import secrets
from typing import TypeGuard

_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_-]{43}")  # secrets.token_urlsafe(32)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def is_token(value: str | None) -> TypeGuard[str]:
    """Whether a cookie value has the shape of new_token(). Anything else (tampered, truncated)
    is replaced, never trusted or stored."""
    return value is not None and _TOKEN_PATTERN.fullmatch(value) is not None
