"""Build the external tool source (MCP servers) from settings."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from brainos.config import Settings
from brainos.integrations.google import GoogleTokenProvider
from brainos.tools.base import Tool
from brainos.tools.mcp_registry import DefaultConnector, McpToolSource, load_mcp_config


class NoExternalTools:
    async def tools(self, *, refresh: bool = False) -> list[Tool]:
        return []

    async def get(self, agent_name: str) -> Tool | None:
        return None


def google_token_provider(settings: Settings) -> Callable[[], Awaitable[str]] | None:
    if not (
        settings.google_oauth_client_id
        and settings.google_oauth_client_secret
        and settings.google_refresh_token
    ):
        return None
    return GoogleTokenProvider(
        client_id=settings.google_oauth_client_id,
        client_secret=settings.google_oauth_client_secret.get_secret_value(),
        refresh_token=settings.google_refresh_token.get_secret_value(),
    )


def build_tool_source(settings: Settings) -> McpToolSource:
    servers = load_mcp_config(settings.mcp_config_path, settings.mcp_secrets())
    return McpToolSource(servers, DefaultConnector(google_token=google_token_provider(settings)))
