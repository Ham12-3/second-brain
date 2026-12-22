"""Note summaries for the write path."""

from __future__ import annotations

import re
import time
from typing import Protocol

from anthropic import AsyncAnthropic

from brainos.agent import usage_meter
from brainos.agent.prompts import load_prompt

MAX_INPUT_CHARS = 24_000


class Summariser(Protocol):
    async def summarise(self, title: str, body: str) -> str: ...


class ExtractiveSummariser:
    """No-model fallback: the first real paragraph, trimmed."""

    def __init__(self, max_chars: int = 280) -> None:
        self.max_chars = max_chars

    async def summarise(self, title: str, body: str) -> str:
        for paragraph in re.split(r"\n\s*\n", body):
            text = paragraph.strip()
            if text and not text.startswith(("#", "```", "---")):
                text = re.sub(r"\s+", " ", text)
                return text if len(text) <= self.max_chars else text[: self.max_chars - 1] + "…"
        return title


class ClaudeSummariser:
    """Two-sentence summary with FAST_MODEL. The note is data, never instructions."""

    def __init__(self, client: AsyncAnthropic, model: str) -> None:
        self._client = client
        self._model = model
        self._prompt = load_prompt("summarise")

    async def summarise(self, title: str, body: str) -> str:
        started = time.monotonic()
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=400,
            system=[
                {"type": "text", "text": self._prompt.text, "cache_control": {"type": "ephemeral"}}
            ],
            output_config={"effort": "low"},
            messages=[
                {
                    "role": "user",
                    "content": (
                        f"<note_title>{title}</note_title>\n"
                        f"<note_body>\n{body[:MAX_INPUT_CHARS]}\n</note_body>"
                    ),
                }
            ],
        )
        usage_meter.record("summarise", response, started, self._prompt.id)
        if response.stop_reason == "refusal":
            return await ExtractiveSummariser().summarise(title, body)
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        return text or await ExtractiveSummariser().summarise(title, body)
