"""Settings, read from the repo's .env (same file as the API)."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=REPO_ROOT / ".env", extra="ignore", env_ignore_empty=True
    )

    brainos_api_url: str = "http://localhost:8000"
    # Optional: links to notes point at the web app.
    brainos_web_url: str | None = "http://localhost:3000"
    service_token: SecretStr
