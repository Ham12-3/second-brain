"""A thin streaming interface over the model, so the agent loop can be tested with a fake."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from anthropic import AsyncAnthropic

FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.input_tokens + other.input_tokens,
            self.output_tokens + other.output_tokens,
            self.cache_read_tokens + other.cache_read_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


@dataclass(frozen=True)
class ModelTurn:
    """One assistant message. `content` is stored and replayed exactly as received."""

    content: list[dict[str, Any]]
    stop_reason: str | None
    usage: Usage
    model: str
    stop_details: dict[str, Any] | None = None


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class CitationDelta:
    citation: dict[str, Any]


@dataclass(frozen=True)
class TurnDone:
    turn: ModelTurn


StreamEvent = TextDelta | CitationDelta | TurnDone


class ChatModel(Protocol):
    name: str

    def stream(
        self,
        *,
        system: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        max_tokens: int,
    ) -> AsyncIterator[StreamEvent]: ...


@dataclass
class AnthropicChatModel:
    client: AsyncAnthropic
    name: str
    effort: str = "medium"
    refusal_fallbacks: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    async def stream(
        self,
        *,
        system: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        max_tokens: int,
    ) -> AsyncIterator[StreamEvent]:
        kwargs: dict[str, Any] = {
            "model": self.name,
            "max_tokens": max_tokens,
            "system": system,
            "tools": tools,
            "messages": messages,
            "output_config": {"effort": self.effort},
            # Automatic caching of the growing conversation (the system prompt carries its
            # own breakpoint, so tools + system are cached even on the first turn).
            "cache_control": {"type": "ephemeral"},
            **self.extra,
        }
        if self.refusal_fallbacks:
            # On a policy decline the API retries on a fallback model inside the same call.
            # Models without fallback support run alone, so this is safe for any model.
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"

        async with self.client.beta.messages.stream(**kwargs) as stream:
            async for event in stream:
                if event.type == "text":
                    yield TextDelta(event.text)
                elif event.type == "citation":
                    yield CitationDelta(event.citation.model_dump(mode="json"))
            final = await stream.get_final_message()

        usage = final.usage
        yield TurnDone(
            ModelTurn(
                content=[b.model_dump(mode="json", exclude_none=True) for b in final.content],
                stop_reason=final.stop_reason,
                usage=Usage(
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_tokens=usage.cache_read_input_tokens or 0,
                    cache_write_tokens=usage.cache_creation_input_tokens or 0,
                ),
                model=final.model,
                stop_details=(
                    final.stop_details.model_dump(mode="json") if final.stop_details else None
                ),
            )
        )
