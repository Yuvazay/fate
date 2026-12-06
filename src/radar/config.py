"""Settings loaded from environment variables (and `.env`, which is gitignored).

Secrets are typed as ``SecretStr`` so they never appear in logs or reprs.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]

# An honest User-Agent that names the tool. Personal contact details are left to the owner's
# .env on purpose (see .env.example); the default carries none.
DEFAULT_USER_AGENT = "FacilioAccountRadar/0.1 (BRSR research bot; respects robots.txt)"


class Settings(BaseSettings):
    """Runtime configuration. Every field maps to an upper-case environment variable."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://radar:radar@localhost:5432/radar"
    llm_provider: Literal["gemini", "groq", "ollama"] = "gemini"
    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    ollama_base_url: str = "http://localhost:11434"
    llm_model: str = ""
    hubspot_private_app_token: SecretStr | None = None
    # HubSpot "service key" (Development > Keys > Service keys). Sent as a Bearer token, like
    # a private-app token; used in preference to it when both are set.
    hubspot_service_key: SecretStr | None = None
    adzuna_app_id: SecretStr | None = None
    adzuna_app_key: SecretStr | None = None
    user_agent: str = DEFAULT_USER_AGENT
    log_level: str = "INFO"

    # Daily request ceilings. 0 = not configured: the caller refuses to use that API, so a
    # quota is never assumed. Fill them from docs/quotas.md after checking current limits.
    llm_daily_request_limit: int = Field(default=0, ge=0)
    adzuna_daily_request_limit: int = Field(default=0, ge=0)
    hubspot_daily_request_limit: int = Field(default=0, ge=0)

    # Seconds between requests to the same host when scraping public pages.
    http_min_interval_seconds: float = Field(default=3.0, ge=0)
    # Minimum seconds between LLM requests (keeps under a free tier's per-minute limit).
    llm_min_interval_seconds: float = Field(default=0.0, ge=0)
    # News source for the signal watcher: "bing" (Bing News RSS) or "google_news"
    # (blocked by news.google.com/robots.txt; kept so the check is visible, see docs).
    news_source: Literal["bing", "google_news"] = "bing"

    # Optional public base URL of the dashboard, used for the radar_brief_url property.
    dashboard_base_url: str = ""

    data_dir: Path = PROJECT_ROOT / "data"
    prompts_dir: Path = PROJECT_ROOT / "prompts"
    docs_dir: Path = PROJECT_ROOT / "docs"

    @field_validator("*", mode="before")
    @classmethod
    def _strip_inline_comment(cls, value: object) -> object:
        """Allow `KEY=value   # comment` lines in .env (as in .env.example)."""
        if isinstance(value, str) and " #" in value:
            value = value.split(" #", 1)[0]
        if isinstance(value, str):
            return value.strip()
        return value

    @property
    def filings_dir(self) -> Path:
        return self.data_dir / "filings"

    @property
    def text_cache_dir(self) -> Path:
        return self.data_dir / "text_cache"

    @property
    def llm_cache_dir(self) -> Path:
        return self.data_dir / "llm_cache"

    @property
    def http_cache_dir(self) -> Path:
        return self.data_dir / "http_cache"

    @property
    def value_props_path(self) -> Path:
        return self.docs_dir / "facilio_value_props.md"

    def hubspot_token(self) -> str:
        """Service key if set, else the private-app token, else ''. Never logged."""
        for secret in (self.hubspot_service_key, self.hubspot_private_app_token):
            if secret is not None and secret.get_secret_value():
                return secret.get_secret_value()
        return ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings (cached)."""
    return Settings()
