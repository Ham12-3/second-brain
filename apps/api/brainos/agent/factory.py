"""Wire the orchestrator from settings."""

from __future__ import annotations

from brainos.agent.llm_client import anthropic_client, require_model
from brainos.agent.model import AnthropicChatModel
from brainos.agent.orchestrator import Orchestrator
from brainos.config import Settings
from brainos.memory.embeddings import get_embedder
from brainos.tools.base import ToolRegistry
from brainos.tools.graph_tools import graph_tools
from brainos.tools.memory_tools import memory_tools


def default_registry() -> ToolRegistry:
    return ToolRegistry([*memory_tools(), *graph_tools()])


def build_orchestrator(settings: Settings) -> Orchestrator:
    model = AnthropicChatModel(
        client=anthropic_client(settings),
        name=require_model(settings.agent_model, "AGENT_MODEL"),
        effort=settings.agent_effort,
        refusal_fallbacks=settings.agent_refusal_fallbacks == "default",
    )
    return Orchestrator(
        model=model,
        registry=default_registry(),
        settings=settings,
        embedder=get_embedder(settings),
    )
