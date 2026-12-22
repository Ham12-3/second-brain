"""Turn captured links and files into markdown, using Claude (Anthropic-only, ADR 0006/0007).

- Web pages: Anthropic's server-side web fetch tool reads the page; we take the fetched text
  straight from the tool result (Claude does not rewrite it). BrainOS itself never requests
  arbitrary URLs, so there is no SSRF surface here.
- PDFs: sent to Claude as a document block and transcribed to markdown.

Captured content is untrusted data. These calls give the model no tools that act outside
BrainOS (web fetch is limited to one fetch of the given URL), so injected instructions in a
page or PDF can at worst produce odd text, which is stored as data.
"""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from anthropic import AsyncAnthropic
from anthropic.types import DocumentBlockParam, WebFetchTool20260318Param

from brainos.agent import usage_meter
from brainos.agent.prompts import load_prompt


class ExtractionError(RuntimeError):
    """Content could not be extracted; the message is safe to show the user."""


@dataclass(frozen=True)
class ExtractedDoc:
    title: str | None
    markdown: str
    fetched_at: datetime | None = None
    pdf_bytes: bytes | None = None  # a URL that turned out to be a PDF


class UrlFetcher(Protocol):
    async def fetch(self, url: str) -> ExtractedDoc: ...


class PdfReader(Protocol):
    async def read(self, data: bytes, filename: str | None) -> ExtractedDoc: ...


def count_pdf_pages(data: bytes) -> int:
    """Cheap page count: number of /Type /Page objects (not /Pages). Good enough for a cap."""
    return len(re.findall(rb"/Type\s*/Page(?![a-zA-Z])", data))


def _block_dict(block: Any) -> dict[str, Any]:
    if isinstance(block, dict):
        return block
    dumped: dict[str, Any] = block.model_dump(mode="json")
    return dumped


def _fetch_result(content: list[Any]) -> dict[str, Any]:
    for raw in content:
        block = _block_dict(raw)
        if block.get("type") == "web_fetch_tool_result":
            result: dict[str, Any] = block.get("content") or {}
            return result
    raise ExtractionError("The page could not be fetched (no fetch result).")


class ClaudeUrlFetcher:
    def __init__(self, client: AsyncAnthropic, model: str, max_content_tokens: int) -> None:
        self._client = client
        self._model = model
        self._max_content_tokens = max_content_tokens
        self._prompt = load_prompt("fetch_url")

    async def fetch(self, url: str) -> ExtractedDoc:
        tool: WebFetchTool20260318Param = {
            "type": "web_fetch_20260318",
            "name": "web_fetch",
            "max_uses": 1,
            "max_content_tokens": self._max_content_tokens,
            # Direct fetch only (no code-execution filtering): we want the raw text.
            "allowed_callers": ["direct"],
        }
        started = time.monotonic()
        response = await self._client.messages.create(
            model=self._model,
            max_tokens=1024,
            system=self._prompt.text,
            output_config={"effort": "low"},
            tools=[tool],
            messages=[{"role": "user", "content": f"Fetch this URL: {url}"}],
        )
        usage_meter.record("fetch_url", response, started, self._prompt.id)
        result = _fetch_result(list(response.content))
        if result.get("type") == "web_fetch_tool_result_error":
            code = result.get("error_code", "unknown")
            raise ExtractionError(f"The page could not be fetched ({code}).")
        document = result.get("content") or {}
        source = document.get("source") or {}
        fetched_at = _parse_time(result.get("retrieved_at"))
        if source.get("media_type") == "application/pdf" and source.get("type") == "base64":
            return ExtractedDoc(
                title=document.get("title"),
                markdown="",
                fetched_at=fetched_at,
                pdf_bytes=base64.b64decode(source.get("data") or ""),
            )
        text = str(source.get("data") or "").strip()
        if not text:
            raise ExtractionError("The page had no readable text (it may need JavaScript).")
        return ExtractedDoc(title=document.get("title"), markdown=text, fetched_at=fetched_at)


class ClaudePdfReader:
    def __init__(self, client: AsyncAnthropic, model: str, max_pages: int) -> None:
        self._client = client
        self._model = model
        self._max_pages = max_pages
        self._prompt = load_prompt("pdf_to_markdown")

    async def read(self, data: bytes, filename: str | None) -> ExtractedDoc:
        if not data.startswith(b"%PDF"):
            raise ExtractionError("That file is not a PDF.")
        pages = count_pdf_pages(data)
        if pages > self._max_pages:
            raise ExtractionError(
                f"The PDF has about {pages} pages; the limit is {self._max_pages}."
            )
        document: DocumentBlockParam = {
            "type": "document",
            "source": {
                "type": "base64",
                "media_type": "application/pdf",
                "data": base64.b64encode(data).decode(),
            },
        }
        if filename:
            document["title"] = filename
        # Large outputs need streaming (SDK timeout guard); the final message is all we use.
        started = time.monotonic()
        async with self._client.messages.stream(
            model=self._model,
            max_tokens=64_000,
            system=self._prompt.text,
            output_config={"effort": "low"},
            messages=[
                {
                    "role": "user",
                    "content": [
                        document,
                        {"type": "text", "text": "Convert this PDF to markdown."},
                    ],
                }
            ],
        ) as stream:
            message = await stream.get_final_message()
        usage_meter.record("read_pdf", message, started, self._prompt.id)
        if message.stop_reason == "refusal":
            raise ExtractionError("The PDF could not be processed.")
        markdown = "".join(b.text for b in message.content if b.type == "text").strip()
        if not markdown:
            raise ExtractionError("No text could be read from the PDF.")
        if message.stop_reason == "max_tokens":
            markdown += "\n\n_(Transcription cut short: the document is very long.)_"
        return ExtractedDoc(title=None, markdown=markdown)


def _parse_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
