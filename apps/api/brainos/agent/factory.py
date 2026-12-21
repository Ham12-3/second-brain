"""Wire agents from settings."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from brainos.agent.llm_client import anthropic_client, require_model
from brainos.agent.model import AnthropicChatModel, ChatModel
from brainos.agent.orchestrator import Orchestrator
from brainos.agent.prompts import load_prompt
from brainos.config import Settings
from brainos.db.enums import BriefKind, RiskLevel
from brainos.memory.embeddings import get_embedder
from brainos.tools.base import Tool, ToolRegistry
from brainos.tools.graph_tools import graph_tools
from brainos.tools.mcp_registry import ToolSource
from brainos.tools.memory_tools import memory_tools

BRIEF_PROMPTS = {BriefKind.MORNING_BRIEF: "brief", BriefKind.WEEKLY_REVIEW: "weekly_review"}


def default_registry() -> ToolRegistry:
    return ToolRegistry([*memory_tools(), *graph_tools()])


def read_only_registry() -> ToolRegistry:
    """Internal tools that only read. Background writers get nothing else."""
    return ToolRegistry([t for t in (*memory_tools(), *graph_tools()) if t.risk is RiskLevel.READ])


def build_chat_model(settings: Settings) -> AnthropicChatModel:
    return AnthropicChatModel(
        client=anthropic_client(settings),
        name=require_model(settings.agent_model, "AGENT_MODEL"),
        effort=settings.agent_effort,
        refusal_fallbacks=settings.agent_refusal_fallbacks == "default",
    )


def build_orchestrator(settings: Settings) -> Orchestrator:
    return Orchestrator(
        model=build_chat_model(settings),
        registry=default_registry(),
        settings=settings,
        embedder=get_embedder(settings),
    )


def brief_tools(settings: Settings, source: ToolSource) -> Callable[[], Awaitable[list[Tool]]]:
    """External tools a brief writer may use: `read` tools of the allowed servers only."""

    async def tools() -> list[Tool]:
        return [
            t
            for t in await source.tools()
            if t.risk is RiskLevel.READ and t.name.split("__", 1)[0] in settings.brief_tool_servers
        ]

    return tools


def build_brief_writer(
    settings: Settings, kind: BriefKind, source: ToolSource, model: ChatModel | None = None
) -> Orchestrator:
    return Orchestrator(
        model=model or build_chat_model(settings),
        registry=read_only_registry(),
        settings=settings,
        embedder=get_embedder(settings),
        prompt=load_prompt(BRIEF_PROMPTS[kind]),
        external_tools=brief_tools(settings, source),
        agent_name=kind.value,
    )
