"""Construct the Anthropic client from settings."""

from __future__ import annotations

from anthropic import AsyncAnthropic

from brainos.config import Settings


class ModelNotConfiguredError(RuntimeError):
    pass


def anthropic_client(settings: Settings) -> AsyncAnthropic:
    # With no key set, the SDK falls back to ANTHROPIC_AUTH_TOKEN or an `ant auth login`
    # profile from the environment.
    if settings.anthropic_api_key is not None:
        return AsyncAnthropic(api_key=settings.anthropic_api_key.get_secret_value())
    return AsyncAnthropic()


def require_model(value: str | None, env_name: str) -> str:
    if not value:
        raise ModelNotConfiguredError(f"{env_name} is not set. Add it to .env.")
    return value
