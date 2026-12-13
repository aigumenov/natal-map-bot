from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    db_dsn: str = "postgresql+asyncpg://natal:natal@localhost:5432/natal"
    max_bot_token: str = ""
    webhook_secret: str = ""
    webhook_public_url: str = ""
    max_api_base: str = "https://platform-api2.max.ru"
    database_url: str = "postgresql+asyncpg://natal:natal@localhost:5432/natal"
    model_config = SettingsConfigDict(env_file=".env")

settings = Settings()  # <-- вот эта строка и была пропущена

@lru_cache
def get_settings() -> Settings:
    return Settings()
