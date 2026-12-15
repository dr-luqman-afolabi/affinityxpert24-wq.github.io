"""Runtime configuration (12-factor: everything comes from environment variables prefixed JETED_)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="JETED_", env_file=".env", extra="ignore")

    env: str = "dev"  # dev | staging | production
    database_url: str = "postgresql+psycopg://jeted_app@127.0.0.1:5432/jeted"
    policy_path: str | None = None  # defaults to backend/policy.json

    @property
    def docs_enabled(self) -> bool:
        return self.env != "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
