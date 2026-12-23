"""Settings from the environment or a .env file."""

from __future__ import annotations

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from crawlmap.logs import LogLevel


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CRAWLMAP_", env_file=".env", extra="ignore")

    max_pages: int = Field(default=1000, ge=1)
    max_depth: int = Field(default=20, ge=0)
    concurrency: int = Field(default=16, ge=1)
    timeout: float = Field(default=20, gt=0)
    user_agent: str = "crawlmap/0.1"
    external: bool = True
    slow_ms: int = Field(default=1500, ge=1)
    large_kb: int = Field(default=2000, ge=1)
    deep_clicks: int = Field(default=5, ge=1)
    log_level: LogLevel = "warning"
    json_logs: bool = False
