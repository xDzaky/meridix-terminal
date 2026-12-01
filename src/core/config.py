"""Typed settings and YAML configuration loader."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = PROJECT_ROOT / "config"


class AppSettings(BaseSettings):
    """Environment-driven application configuration with safe defaults."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = Field(default="development", alias="APP_ENV")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    execution_mode: str = Field(default="signal_only", alias="EXECUTION_MODE")

    redis_url: str = Field(default="redis://localhost:6379/0", alias="REDIS_URL")
    database_url: str = Field(
        default="postgresql+asyncpg://postgres:postgres_dev_only@localhost:5432/rt_market",
        alias="DATABASE_URL",
    )
    sqlite_fallback_path: str = Field(
        default=str(PROJECT_ROOT / "data" / "rt_market.sqlite3"),
        alias="SQLITE_FALLBACK_PATH",
    )

    twelvedata_api_key: str = Field(default="", alias="TWELVEDATA_API_KEY")
    fred_api_key: str = Field(default="", alias="FRED_API_KEY")
    cryptoquant_api_key: str = Field(default="", alias="CRYPTOQUANT_API_KEY")
    glassnode_api_key: str = Field(default="", alias="GLASSNODE_API_KEY")
    coinglass_api_key: str = Field(default="", alias="COINGLASS_API_KEY")

    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.5-pro", alias="GEMINI_MODEL")

    telegram_bot_token: str = Field(default="", alias="TELEGRAM_BOT_TOKEN")
    telegram_chat_id: str = Field(default="", alias="TELEGRAM_CHAT_ID")

    default_account_equity_usd: float = Field(default=100_000.0, alias="DEFAULT_ACCOUNT_EQUITY_USD")
    default_risk_pct: float = Field(default=0.75, alias="DEFAULT_RISK_PCT")
    max_risk_pct: float = Field(default=1.00, alias="MAX_RISK_PCT")
    min_risk_pct: float = Field(default=0.50, alias="MIN_RISK_PCT")

    api_host: str = Field(default="0.0.0.0", alias="API_HOST")
    api_port: int = Field(default=8000, alias="API_PORT")
    cors_origins: str = Field(
        default="http://localhost:3000,http://localhost:5173,http://localhost:8000",
        alias="CORS_ORIGINS",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]


@lru_cache(maxsize=1)
def get_settings() -> AppSettings:
    return AppSettings()


@lru_cache(maxsize=8)
def load_yaml_config(filename: str) -> dict[str, Any]:
    path = CONFIG_DIR / filename
    if not path.exists():
        raise FileNotFoundError(f"Configuration file missing: {path}")
    with path.open("r", encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    return loaded if isinstance(loaded, dict) else {}
