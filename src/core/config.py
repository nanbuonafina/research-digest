"""Centralized, validated application configuration.

All settings come from environment variables (optionally loaded from a local
``.env`` file). Nothing sensitive is hard-coded or versioned. Settings that only
some commands need (Supabase, e-mail) are validated lazily by
``require_supabase`` / ``require_email`` so that, for example, the collector can
run a dry-run without e-mail credentials.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from src.core.exceptions import ConfigurationError

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_CATEGORY_RE = re.compile(r"^[a-z\-]+(\.[A-Za-z\-]+)?$")
_EMAIL_RE = re.compile(r"^[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+$")
_TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _split_csv(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list | tuple):
        items = [str(v) for v in value]
    else:
        items = str(value).split(",")
    return [item.strip() for item in items if item and item.strip()]


CsvList = Annotated[list[str], NoDecode]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        populate_by_name=True,
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_env: Literal["development", "production", "test"] = "development"
    app_timezone: str = "America/Recife"

    supabase_url: str = ""
    # Server-side key that bypasses RLS. Supabase's new key system calls it the
    # "secret key" (sb_secret_...); legacy projects call it "service_role" (JWT).
    supabase_service_role_key: SecretStr = Field(
        default=SecretStr(""),
        validation_alias=AliasChoices(
            "supabase_service_role_key",
            "supabase_secret_key",
            "SUPABASE_SERVICE_ROLE_KEY",
            "SUPABASE_SECRET_KEY",
        ),
    )

    arxiv_base_url: str = "https://export.arxiv.org/api/query"
    arxiv_categories: CsvList = Field(
        default_factory=lambda: [
            "cs.AI",
            "cs.LG",
            "cs.CL",
            "cs.CV",
            "cs.SE",
            "cs.IR",
            "cs.CR",
            "cs.RO",
        ]
    )
    arxiv_keywords: CsvList = Field(default_factory=list)
    arxiv_max_results: int = Field(default=200, ge=1, le=2000)
    arxiv_max_total_results: int = Field(default=10000, ge=1, le=30000)
    arxiv_lookback_days: int = Field(default=3, ge=1, le=3650)
    arxiv_overlap_hours: int = Field(default=96, ge=0, le=24 * 30)
    arxiv_max_retries: int = Field(default=3, ge=0, le=10)
    arxiv_request_delay_seconds: float = Field(default=3.0, ge=0)
    arxiv_timeout_seconds: float = Field(default=60.0, gt=0)

    digest_max_papers: int = Field(default=10, ge=1, le=200)
    digest_send_empty: bool = False
    digest_lookback_days: int = Field(default=7, ge=1, le=365)
    selection_categories: CsvList = Field(default_factory=list)
    selection_keywords: CsvList = Field(default_factory=list)
    selection_keyword_mode: Literal["all", "boost"] = "boost"
    digest_output_dir: Path = Path("data/digests")
    interest_profile_path: Path = Path("profiles/interest_profile.md")

    email_provider: Literal["resend"] = "resend"
    resend_api_key: SecretStr = SecretStr("")
    email_from: str = ""
    email_to: CsvList = Field(default_factory=list)

    scheduler_time: str = "08:00"

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_dir: Path = Path("logs")

    # -- validators -------------------------------------------------------

    @field_validator(
        "arxiv_categories",
        "arxiv_keywords",
        "selection_categories",
        "selection_keywords",
        "email_to",
        mode="before",
    )
    @classmethod
    def _parse_csv(cls, value: object) -> list[str]:
        return _split_csv(value)

    @field_validator("arxiv_categories", "selection_categories")
    @classmethod
    def _validate_categories(cls, value: list[str]) -> list[str]:
        bad = [c for c in value if not _CATEGORY_RE.match(c)]
        if bad:
            raise ValueError(f"invalid arXiv category code(s): {bad}")
        return value

    @field_validator("arxiv_categories")
    @classmethod
    def _require_categories(cls, value: list[str]) -> list[str]:
        if not value:
            raise ValueError("ARXIV_CATEGORIES must contain at least one category")
        return value

    @field_validator("app_timezone")
    @classmethod
    def _validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {value}") from exc
        return value

    @field_validator("scheduler_time")
    @classmethod
    def _validate_time(cls, value: str) -> str:
        if not _TIME_RE.match(value.strip()):
            raise ValueError("SCHEDULER_TIME must be HH:MM (24h)")
        return value.strip()

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_level(cls, value: object) -> object:
        return value.upper() if isinstance(value, str) else value

    @field_validator("supabase_url")
    @classmethod
    def _validate_supabase_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith("https://") and "localhost" not in value:
            raise ValueError("SUPABASE_URL must be an https:// URL")
        return value

    # -- derived values -----------------------------------------------------

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.app_timezone)

    @property
    def effective_selection_categories(self) -> list[str]:
        return self.selection_categories or self.arxiv_categories

    def resolve_path(self, path: Path) -> Path:
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def digest_dir(self) -> Path:
        return self.resolve_path(self.digest_output_dir)

    @property
    def logs_dir(self) -> Path:
        return self.resolve_path(self.log_dir)

    @property
    def profile_file(self) -> Path:
        return self.resolve_path(self.interest_profile_path)

    # -- lazy requirement checks -------------------------------------------

    def supabase_problems(self) -> list[str]:
        problems = []
        if not self.supabase_url:
            problems.append("SUPABASE_URL is not set")
        if not self.supabase_service_role_key.get_secret_value():
            problems.append("SUPABASE_SECRET_KEY (or SUPABASE_SERVICE_ROLE_KEY) is not set")
        return problems

    def email_problems(self) -> list[str]:
        problems = []
        if self.email_provider == "resend" and not self.resend_api_key.get_secret_value():
            problems.append("RESEND_API_KEY is not set")
        if not self.email_from:
            problems.append("EMAIL_FROM is not set")
        elif not _EMAIL_RE.match(_extract_address(self.email_from)):
            problems.append(
                "EMAIL_FROM is not a valid address (use 'Name <addr@domain>' or 'addr@domain')"
            )
        if not self.email_to:
            problems.append("EMAIL_TO is not set")
        else:
            bad = [a for a in self.email_to if not _EMAIL_RE.match(a)]
            if bad:
                problems.append(f"EMAIL_TO has invalid address(es): {len(bad)}")
        return problems

    def require_supabase(self) -> None:
        problems = self.supabase_problems()
        if problems:
            raise ConfigurationError("Supabase is not configured: " + "; ".join(problems))

    def require_email(self) -> None:
        problems = self.email_problems()
        if problems:
            raise ConfigurationError("E-mail is not configured: " + "; ".join(problems))


def _extract_address(value: str) -> str:
    match = re.search(r"<([^>]+)>", value)
    return (match.group(1) if match else value).strip()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process. Raises ConfigurationError on invalid values."""
    try:
        return Settings()
    except ValueError as exc:  # pydantic ValidationError subclasses ValueError
        raise ConfigurationError(f"Invalid configuration: {exc}") from exc
