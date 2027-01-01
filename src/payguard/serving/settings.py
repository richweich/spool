from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Decision service config, read from PAYGUARD_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="PAYGUARD_", frozen=True)

    redis_url: str = "redis://localhost:6379/1"  # db 1: the store's rate limits use db 0
    # The store waits about 150 ms for the whole decision. Redis gets a slice of it: past this,
    # the request fails fast with 503 and the store's fallback decides.
    redis_timeout_seconds: float = 0.05
    host: str = "127.0.0.1"
    port: int = 8100
    log_level: str = "INFO"
