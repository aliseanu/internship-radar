"""Runtime configuration, read from environment variables and an optional `.env` file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(
        default="postgresql://radar:radar@127.0.0.1:5432/radar",
        description="PostgreSQL connection string used by the pipeline.",
    )
    test_database_url: str | None = Field(
        default=None,
        description="Server used by the test suite; each test creates its own temporary database.",
    )
    migrations_dir: Path = PROJECT_ROOT / "sql" / "migrations"
    config_dir: Path = PROJECT_ROOT / "config"

    # HTTP politeness
    user_agent: str = "PraktikumsRadar/0.1 (+https://github.com/aliseanu)"
    request_delay_seconds: float = Field(default=2.0, ge=0.5)
    request_timeout_seconds: float = Field(default=20.0, gt=0)

    # LLM: one provider per task. LLM_PROVIDER is the enrichment of public postings (kept under
    # its old name so existing .env files keep working); LLM_PROVIDER_MAIL classifies private mails.
    llm_provider: Literal["none", "gemini", "ollama"] = "none"
    llm_provider_mail: Literal["none", "gemini", "ollama"] = "ollama"
    # Private mails may only go to a cloud model if this is switched on explicitly.
    allow_mail_to_cloud: bool = False
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b"
    # Small CPU-only models are slow (about 5-30 s per mail) and must not "think" first.
    ollama_timeout_seconds: float = Field(default=300.0, gt=0)
    ollama_num_ctx: int = Field(default=8192, ge=1024)
    ollama_num_predict: int = Field(default=512, ge=64)
    ollama_think: bool | None = Field(
        default=False, description="Sent as `think`; None leaves it out for models without it."
    )
    # Free tiers limit requests per minute; one call every 6 s stays below 10 per minute.
    llm_min_interval_seconds: float = Field(default=6.0, ge=0)
    llm_timeout_seconds: float = Field(default=60.0, gt=0)
    # Longer postings are cut; requirements are almost always within the first 15,000 characters.
    enrich_max_chars: int = Field(default=15_000, ge=1_000)

    # Application tracker (Gmail, read-only)
    mail_max_chars: int = Field(default=12_000, ge=1_000)
    mail_first_run_days: int = Field(default=90, ge=1)
    gmail_credentials_file: Path = PROJECT_ROOT / "secrets" / "credentials.json"
    gmail_token_file: Path = PROJECT_ROOT / "secrets" / "token.json"

    # Dashboard (read-only web page). Reachable only from this PC unless DASHBOARD_HOST is
    # 0.0.0.0, which requires a password: the page shows private application data.
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = Field(default=8050, ge=1, le=65535)
    dashboard_password: SecretStr | None = None
    dashboard_profile: str | None = Field(
        default=None, description="Profile id for the postings tab; default: latest matched."
    )

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
