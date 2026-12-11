from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "Pomodoro Task Tracker"
    app_env: str = "development"
    secret_key: str = "local-development-secret-key-do-not-use-in-production"
    access_token_expire_minutes: int = 60 * 24 * 7
    database_url: str = "sqlite:///./task_tracker.db"
    app_timezone: str = "Europe/Moscow"
    demo_usernames: str = ""
    mcp_enabled: bool = True
    mcp_allowed_hosts: str = "todo.flowofai.ru,localhost,127.0.0.1"
    mcp_rate_limit_per_minute: int = 60

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()


def is_demo_username(username: str) -> bool:
    names = {name.strip().casefold() for name in settings.demo_usernames.split(",") if name.strip()}
    return username.strip().casefold() in names
