import hashlib
import hmac


def sha256_hex(value: str) -> str:
    """For random tokens (session, device): already unguessable, so a plain hash suffices."""
    return hashlib.sha256(value.encode()).hexdigest()


def keyed_hash(key: str, value: str) -> str:
    """HMAC-SHA256, for low-entropy identifiers such as emails. A plain hash of an email can be
    reversed by hashing a list of known emails; without the key, it can't."""
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()
