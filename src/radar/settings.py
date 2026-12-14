"""Runtime configuration, read from environment variables and an optional `.env` file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql://radar:radar@localhost:5432/radar",
        description="PostgreSQL connection string used by the pipeline.",
    )
    test_database_url: str | None = Field(
        default=None,
        description="Server used by the test suite; each test creates its own temporary database.",
    )
    migrations_dir: Path = PROJECT_ROOT / "sql" / "migrations"
    config_dir: Path = PROJECT_ROOT / "config"

    # HTTP politeness
    user_agent: str = "PraktikumsRadar/0.1 (+https://github.com/aliseanu/praktikums-radar)"
    request_delay_seconds: float = Field(default=2.0, ge=0.5)
    request_timeout_seconds: float = Field(default=20.0, gt=0)

    # LLM
    llm_provider: Literal["none", "gemini", "ollama"] = "none"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b"

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
