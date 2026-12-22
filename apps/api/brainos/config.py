"""Application settings.

Everything configurable lives here and is read from the environment (or `.env`).
Model names are never hard-coded anywhere else: code reads `settings.agent_model`
and `settings.fast_model`.
"""

from __future__ import annotations

from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, PostgresDsn, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


Effort = Literal["low", "medium", "high", "xhigh", "max"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        env_ignore_empty=True,
    )

    # Identity. The product name is set here and only here.
    app_name: str = "BrainOS"
    environment: Environment = Environment.DEVELOPMENT
    log_level: str = "INFO"
    timezone: str = "Europe/London"

    # Database
    database_url: PostgresDsn = PostgresDsn(
        "postgresql+psycopg://brainos:brainos@localhost:5433/brainos"
    )
    test_database_url: PostgresDsn | None = None

    # Models. No defaults on purpose: set them in .env.
    anthropic_api_key: SecretStr | None = None
    agent_model: str | None = None
    fast_model: str | None = None
    agent_effort: Effort = "medium"

    # Embeddings: off by default (Anthropic-only stack, ADR 0006). Keyword search is made
    # semantic by Claude enrichment instead. "fake" is a deterministic test embedder.
    embedding_provider: Literal["none", "fake"] = "none"
    embedding_dimensions: int = Field(default=1536, gt=0)  # size of the (unused) vector column

    # Agent
    agent_max_iterations: int = Field(default=8, gt=0)
    agent_max_tokens: int = Field(default=16000, gt=0)
    # "default" = the API's server-side refusal fallback; "off" disables it.
    agent_refusal_fallbacks: Literal["default", "off"] = "default"

    # Ingestion
    summarise_on_ingest: bool = True
    # Claude (FAST_MODEL) writes a context line and search terms per chunk for keyword search.
    enrich_on_ingest: bool = True
    # After a note is filed, classify it into PARA and extract entities, facts, tasks,
    # commitments and episodes. ORGANISER_MODEL defaults to FAST_MODEL.
    organise_on_ingest: bool = True
    organiser_model: str | None = None
    chunk_max_tokens: int = Field(default=350, gt=50)

    # Retrieval. All weights live here so evals can sweep them.
    search_candidates: int = Field(default=40, gt=0)
    search_rrf_k: int = Field(default=60, gt=0)
    search_vector_weight: float = 1.0
    search_keyword_weight: float = 1.0
    search_recency_weight: float = 0.1
    search_recency_half_life_days: float = Field(default=180.0, gt=0)
    search_entity_boost: float = 0.2
    search_max_chunks_per_note: int = Field(default=2, gt=0)
    # ts_rank_cd weights for tsvector labels {D, C, B, A}: A = title/heading trail,
    # B = chunk text, C = Claude enrichment (context line + search terms).
    search_fts_weights: tuple[float, float, float, float] = (0.1, 0.2, 0.4, 1.0)
    search_rerank: bool = False

    # Capture (Phase 2)
    blob_dir: Path = REPO_ROOT / "data" / "blobs"  # uploaded files; object storage in production
    max_upload_mb: int = Field(default=20, gt=0)
    pdf_max_pages: int = Field(default=100, gt=0)
    url_max_content_tokens: int = Field(default=60_000, gt=1000)
    # Shared secret the Telegram bot (and other trusted services) use to call the API as the
    # owner. Long and random; rotate by changing it in both places.
    service_token: SecretStr | None = None

    # External tools via MCP (Phase 4, ADR 0009). Secrets referenced as ${NAME} in the config.
    mcp_config_path: Path = REPO_ROOT / "config" / "mcp_servers.yaml"
    github_token: SecretStr | None = None
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: SecretStr | None = None
    google_refresh_token: SecretStr | None = None
    approval_ttl_days: int = Field(default=7, gt=0)

    # Evals use their own database, wiped on every run.
    eval_database_url: PostgresDsn | None = None

    # Web auth
    web_password_hash: SecretStr | None = None
    session_secret: SecretStr | None = None
    session_ttl_hours: int = Field(default=24 * 14, gt=0)
    # Failed logins allowed per window, counted across all callers (one account, and the API
    # sees the web server as the caller). Further attempts get 429 until the window passes.
    login_max_failures: int = Field(default=10, gt=0)
    login_window_minutes: float = Field(default=15, gt=0)

    # Telegram
    telegram_bot_token: SecretStr | None = None
    telegram_allowed_chat_id: int | None = None

    # Scheduled jobs: cron expressions evaluated in `timezone`.
    morning_brief_cron: str = "30 7 * * 1-5"
    weekly_review_cron: str = "0 18 * * 0"
    commitment_check_cron: str = "0 8 * * *"
    scheduled_jobs_enabled: bool = True
    # A run missed (worker down, laptop asleep) still happens if the worker is back within this.
    morning_brief_grace_hours: float = Field(default=3, ge=0)
    weekly_review_grace_hours: float = Field(default=12, ge=0)
    commitment_check_grace_hours: float = Field(default=12, ge=0)
    commitment_due_soon_days: int = Field(default=2, ge=0)
    quiet_project_days: int = Field(default=21, gt=0)
    # External servers whose read tools the brief writers may use (e.g. today's calendar).
    brief_tool_servers: list[str] = ["calendar"]

    @field_validator("database_url", "test_database_url", "eval_database_url")
    @classmethod
    def _require_psycopg_driver(cls, v: PostgresDsn | None) -> PostgresDsn | None:
        # One driver everywhere (SQLAlchemy and the job queue both use psycopg 3).
        if v is not None and v.scheme != "postgresql+psycopg":
            raise ValueError("database URLs must use the postgresql+psycopg:// scheme")
        return v

    @field_validator("timezone")
    @classmethod
    def _valid_timezone(cls, v: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown timezone: {v}") from exc
        return v

    @field_validator("morning_brief_cron", "weekly_review_cron", "commitment_check_cron")
    @classmethod
    def _valid_cron(cls, v: str) -> str:
        from croniter import croniter

        if not croniter.is_valid(v):
            raise ValueError(f"not a valid cron expression: {v!r}")
        return v

    def mcp_secrets(self) -> dict[str, str | None]:
        """Values that config/mcp_servers.yaml may reference as ${NAME}."""

        def reveal(value: SecretStr | None) -> str | None:
            return value.get_secret_value() if value is not None else None

        return {
            "GITHUB_TOKEN": reveal(self.github_token),
            "GOOGLE_REFRESH_TOKEN": reveal(self.google_refresh_token),
        }

    def secret_values(self) -> list[str]:
        """Every configured secret, for log redaction."""
        secrets = [
            self.anthropic_api_key,
            self.web_password_hash,
            self.session_secret,
            self.telegram_bot_token,
            self.service_token,
            self.github_token,
            self.google_oauth_client_secret,
            self.google_refresh_token,
        ]
        values = [s.get_secret_value() for s in secrets if s is not None]
        if self.database_url.hosts():
            password = self.database_url.hosts()[0].get("password")
            if password:
                values.append(password)
        return [v for v in values if len(v) >= 6]


@lru_cache
def get_settings() -> Settings:
    return Settings()
