from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    """Runtime config, read from STORE_API_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="STORE_API_", frozen=True)

    db_host: str
    db_port: int = 5432
    db_name: str = "store"
    db_user: str = "store"
    db_password: SecretStr

    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    readiness_timeout_seconds: float = 2.0

    def database_url(self) -> URL:
        # URL.create escapes special characters and masks the password when printed.
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
