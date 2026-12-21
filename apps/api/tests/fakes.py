"""Test doubles for the model."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from brainos.agent.model import ModelTurn, StreamEvent, TextDelta, TurnDone, Usage

Script = Callable[[list[dict[str, Any]]], ModelTurn]


@dataclass
class FakeChatModel:
    """Replays scripted turns. Each script step sees the messages sent so far."""

    steps: list[Script]
    name: str = "claude-opus-5-5"
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def stream(
        self,
        *,
        system: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        max_tokens: int,
    ) -> AsyncIterator[StreamEvent]:
        self.calls.append({"system": system, "tools": tools, "messages": copy.deepcopy(messages)})
        if not self.steps:
            raise AssertionError("FakeChatModel ran out of scripted turns")
        turn = self.steps.pop(0)(messages)
        for block in turn.content:
            if block.get("type") == "text":
                yield TextDelta(block["text"])
        yield TurnDone(turn)


USAGE = Usage(input_tokens=1000, output_tokens=100, cache_read_tokens=500, cache_write_tokens=0)


def tool_call(name: str, args: dict[str, Any], call_id: str = "toolu_1") -> Script:
    def step(_: list[dict[str, Any]]) -> ModelTurn:
        return ModelTurn(
            content=[
                {"type": "thinking", "thinking": "", "signature": "sig-abc"},
                {"type": "tool_use", "id": call_id, "name": name, "input": args},
            ],
            stop_reason="tool_use",
            usage=USAGE,
            model="claude-opus-5-5",
        )

    return step


def answer_citing_first_result(prefix: str = "You chose ") -> Script:
    """Answer with a citation of the first search_result found in the last tool result."""

    def step(messages: list[dict[str, Any]]) -> ModelTurn:
        result = next(
            block
            for msg in reversed(messages)
            if msg["role"] == "user" and isinstance(msg["content"], list)
            for tr in msg["content"]
            if tr.get("type") == "tool_result" and isinstance(tr.get("content"), list)
            for block in tr["content"]
            if block.get("type") == "search_result"
        )
        cited = result["content"][0]["text"]
        return ModelTurn(
            content=[
                {"type": "text", "text": prefix},
                {
                    "type": "text",
                    "text": "Postgres.",
                    "citations": [
                        {
                            "type": "search_result_location",
                            "source": result["source"],
                            "title": result["title"],
                            "cited_text": cited,
                            "search_result_index": 0,
                            "start_block_index": 0,
                            "end_block_index": 1,
                        }
                    ],
                },
            ],
            stop_reason="end_turn",
            usage=USAGE,
            model="claude-opus-5-5",
        )

    return step


def plain_answer(text: str) -> Script:
    def step(_: list[dict[str, Any]]) -> ModelTurn:
        return ModelTurn(
            content=[{"type": "text", "text": text}],
            stop_reason="end_turn",
            usage=USAGE,
            model="claude-opus-5-5",
        )

    return step
