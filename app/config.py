from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Shortly - Distributed URL Shortener"
    base_url: str = "http://localhost:8000"
    debug: bool = False

    # PostgreSQL
    database_url: str = "postgresql+asyncpg://shortener:shortener_pass@localhost:5432/shortener"
    db_pool_size: int = 20
    db_max_overflow: int = 30

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    cache_ttl_seconds: int = 3600
    negative_cache_ttl_seconds: int = 60

    # Distributed ID Generator
    id_block_size: int = 1000
    id_start_offset: int = 100_000_000

    # Rate limiting (requests per window in seconds)
    rate_limit_enabled: bool = True
    rate_limit_shorten_requests: int = 30
    rate_limit_shorten_window: int = 60
    rate_limit_redirect_requests: int = 120
    rate_limit_redirect_window: int = 60
    rate_limit_analytics_requests: int = 60
    rate_limit_analytics_window: int = 60


@lru_cache
def get_settings() -> Settings:
    return Settings()
