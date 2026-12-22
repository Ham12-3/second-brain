from __future__ import annotations

import base64
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brainos.api.app import create_app
from brainos.config import Settings
from brainos.db.enums import ItemStatus, SourceKind
from brainos.db.models import Item, Note, User
from brainos.ingest.extractors import (
    ClaudePdfReader,
    ClaudeUrlFetcher,
    ExtractedDoc,
    ExtractionError,
    count_pdf_pages,
)
from brainos.ingest.summarise import ExtractiveSummariser
from brainos.ingest.vault import process_one
from brainos.memory.write import PDF, URL, WriteDeps, capture_file, capture_url, process_item
from brainos.storage import LocalBlobStore
from tests.test_api import SharedDb

SERVICE_TOKEN = "service-token-for-tests-0123456789"
PDF_BYTES = (
    b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >>\n"
    b"2 0 obj << /Type /Pages >>\n3 0 obj << /Type /Page >>\n%%EOF"
)
AUTH = {"Authorization": f"Bearer {SERVICE_TOKEN}"}


@dataclass
class Harness:
    client: AsyncClient
    queued: list[uuid.UUID] = field(default_factory=list)


@pytest.fixture
async def harness(
    settings: Settings,
    sessionmaker: async_sessionmaker[AsyncSession],
    engine: AsyncEngine,
    user: User,
    tmp_path: Path,
) -> AsyncIterator[Harness]:
    cfg = settings.model_copy(
        update={
            "service_token": SecretStr(SERVICE_TOKEN),
            "blob_dir": tmp_path / "blobs",
            "max_upload_mb": 1,
        }
    )
    queued: list[uuid.UUID] = []

    async def enqueue(item_id: uuid.UUID) -> None:
        queued.append(item_id)

    app = create_app(cfg, database=SharedDb(sessionmaker, engine), enqueue=enqueue)  # type: ignore[arg-type]
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield Harness(client, queued)


async def test_service_token_acts_as_owner_and_wrong_token_is_rejected(harness: Harness) -> None:
    ok = await harness.client.post("/capture/text", json={"text": "hello"}, headers=AUTH)
    assert ok.status_code == 201
    bad = await harness.client.post(
        "/capture/text", json={"text": "hello"}, headers={"Authorization": "Bearer nope"}
    )
    assert bad.status_code == 401


async def test_capture_text_is_queued_once(harness: Harness, session: AsyncSession) -> None:
    first = await harness.client.post(
        "/capture/text", json={"text": "Call the plumber", "kind": "telegram"}, headers=AUTH
    )
    again = await harness.client.post(
        "/capture/text", json={"text": "Call the plumber", "kind": "telegram"}, headers=AUTH
    )
    assert first.json()["created"] is True and again.json()["created"] is False
    assert harness.queued == [uuid.UUID(first.json()["item_id"])]


async def test_capture_from_mcp_records_its_source(harness: Harness, session: AsyncSession) -> None:
    from brainos.db.enums import SourceKind
    from brainos.db.models import Item, Source

    resp = await harness.client.post(
        "/capture/text", json={"text": "# From Claude\n\nA decision.", "kind": "mcp"}, headers=AUTH
    )
    assert resp.status_code == 201
    item = await session.get(Item, uuid.UUID(resp.json()["item_id"]))
    assert item is not None
    source = await session.get(Source, item.source_id)
    assert source is not None and source.kind is SourceKind.MCP


async def test_message_that_is_only_a_link_is_saved_as_a_link(
    harness: Harness, session: AsyncSession
) -> None:
    resp = await harness.client.post(
        "/capture/text", json={"text": "  https://example.com/post?id=1 "}, headers=AUTH
    )
    item = await session.get(Item, uuid.UUID(resp.json()["item_id"]))
    assert item is not None and item.content_type == URL
    assert item.raw_text == "https://example.com/post?id=1"


@pytest.mark.parametrize(
    ("url", "detail"),
    [("ftp://example.com/file", "http(s)"), ("https://example.com/" + "a" * 300, "250")],
)
async def test_bad_links_are_rejected(harness: Harness, url: str, detail: str) -> None:
    resp = await harness.client.post("/capture/url", json={"url": url}, headers=AUTH)
    assert resp.status_code == 422
    assert detail in resp.json()["detail"]


async def test_pdf_upload_is_stored_once(
    harness: Harness, session: AsyncSession, tmp_path: Path
) -> None:
    url = "/capture/file?filename=Report%20Q3.pdf&kind=telegram"
    first = await harness.client.post(url, content=PDF_BYTES, headers=AUTH)
    again = await harness.client.post(url, content=PDF_BYTES, headers=AUTH)
    assert first.status_code == 201 and again.json()["created"] is False
    item = await session.get(Item, uuid.UUID(first.json()["item_id"]))
    assert item is not None and item.content_type == PDF and item.raw_text is None
    assert item.blob_path is not None
    assert await LocalBlobStore(tmp_path / "blobs").read(item.blob_path) == PDF_BYTES


async def test_markdown_upload_is_stored_as_text(harness: Harness, session: AsyncSession) -> None:
    resp = await harness.client.post(
        "/capture/file?filename=ideas.md", content=b"# Ideas\n\nBuild a shed.", headers=AUTH
    )
    item = await session.get(Item, uuid.UUID(resp.json()["item_id"]))
    assert item is not None and item.content_type == "text/markdown"
    assert item.raw_text is not None and "Build a shed" in item.raw_text


async def test_unsupported_and_oversized_files_are_refused(harness: Harness) -> None:
    exe = await harness.client.post("/capture/file?filename=x.exe", content=b"MZ...", headers=AUTH)
    assert exe.status_code == 422
    fake_pdf = await harness.client.post(
        "/capture/file?filename=x.pdf", content=b"not a pdf", headers=AUTH
    )
    assert fake_pdf.status_code == 422
    big = await harness.client.post(
        "/capture/file?filename=big.pdf", content=b"%PDF" + b"0" * (2 * 1024 * 1024), headers=AUTH
    )
    assert big.status_code == 413
    assert harness.queued == []


async def test_inbox_lists_items_and_retries_failed_ones(
    harness: Harness, session: AsyncSession, user: User
) -> None:
    ok = await harness.client.post(
        "/capture/text", json={"text": "# Shed plan\n\nPaint it green."}, headers=AUTH
    )
    bad = await harness.client.post("/capture/url", json={"url": "https://x.test/a"}, headers=AUTH)
    failed = await session.get(Item, uuid.UUID(bad.json()["item_id"]))
    assert failed is not None
    failed.status = ItemStatus.FAILED
    failed.error = "ExtractionError: The page could not be fetched (url_not_accessible)."
    await session.commit()

    listing = (await harness.client.get("/inbox", headers=AUTH)).json()
    by_id = {row["id"]: row for row in listing}
    assert by_id[ok.json()["item_id"]]["label"] == "Shed plan"
    assert by_id[bad.json()["item_id"]]["label"] == "https://x.test/a"
    assert by_id[bad.json()["item_id"]]["retryable"] is True

    only_failed = (await harness.client.get("/inbox?status=failed", headers=AUTH)).json()
    assert [row["id"] for row in only_failed] == [bad.json()["item_id"]]

    harness.queued.clear()
    retry = await harness.client.post(f"/inbox/{bad.json()['item_id']}/retry", headers=AUTH)
    assert retry.status_code == 200
    assert harness.queued == [uuid.UUID(bad.json()["item_id"])]
    await session.refresh(failed)
    assert failed.status is ItemStatus.INBOX and failed.error is None

    missing = await harness.client.post(f"/inbox/{uuid.uuid4()}/retry", headers=AUTH)
    assert missing.status_code == 404


async def test_processed_items_cannot_be_retried(harness: Harness, session: AsyncSession) -> None:
    resp = await harness.client.post("/capture/text", json={"text": "done"}, headers=AUTH)
    item = await session.get(Item, uuid.UUID(resp.json()["item_id"]))
    assert item is not None
    item.status = ItemStatus.PROCESSED
    await session.commit()
    retry = await harness.client.post(f"/inbox/{item.id}/retry", headers=AUTH)
    assert retry.status_code == 409


# --- processing links and PDFs ---------------------------------------------------------


@dataclass
class FakeFetcher:
    doc: ExtractedDoc | None = None
    error: str | None = None
    calls: list[str] = field(default_factory=list)

    async def fetch(self, url: str) -> ExtractedDoc:
        self.calls.append(url)
        if self.error:
            raise ExtractionError(self.error)
        assert self.doc is not None
        return self.doc


@dataclass
class FakePdfReader:
    markdown: str = "# Quarterly report\n\nRevenue grew 12%."
    calls: list[str | None] = field(default_factory=list)

    async def read(self, data: bytes, filename: str | None) -> ExtractedDoc:
        assert data.startswith(b"%PDF")
        self.calls.append(filename)
        return ExtractedDoc(title=None, markdown=self.markdown)


def deps_with(tmp_path: Path, **kwargs: Any) -> WriteDeps:
    return WriteDeps(
        embedder=None,
        summariser=ExtractiveSummariser(),
        blobs=LocalBlobStore(tmp_path / "blobs"),
        **kwargs,
    )


async def test_link_becomes_a_note_with_title_source_and_date(
    session: AsyncSession, user: User, tmp_path: Path
) -> None:
    fetcher = FakeFetcher(
        ExtractedDoc(
            title="How we scaled Postgres",
            markdown="We sharded by tenant.\n\nIt worked.",
            fetched_at=datetime(2026, 12, 20, tzinfo=UTC),
        )
    )
    item, _ = await capture_url(
        session, user_id=user.id, kind=SourceKind.TELEGRAM, url="https://blog.test/pg"
    )
    note = await process_item(session, item.id, deps_with(tmp_path, url_fetcher=fetcher))
    assert fetcher.calls == ["https://blog.test/pg"]
    assert note.title == "How we scaled Postgres"
    assert note.source_path == "https://blog.test/pg"
    assert note.occurred_at == datetime(2026, 12, 20, tzinfo=UTC)
    assert "We sharded by tenant." in note.body
    assert note.summary == "We sharded by tenant."


async def test_link_to_a_pdf_is_read_as_a_pdf(
    session: AsyncSession, user: User, tmp_path: Path
) -> None:
    fetcher = FakeFetcher(ExtractedDoc(title="paper.pdf", markdown="", pdf_bytes=PDF_BYTES))
    reader = FakePdfReader()
    item, _ = await capture_url(
        session, user_id=user.id, kind=SourceKind.MANUAL, url="https://x.test/paper.pdf"
    )
    note = await process_item(
        session, item.id, deps_with(tmp_path, url_fetcher=fetcher, pdf_reader=reader)
    )
    assert note.title == "Quarterly report"
    assert item.blob_path is not None


async def test_uploaded_pdf_becomes_a_note(
    session: AsyncSession, user: User, tmp_path: Path
) -> None:
    deps = deps_with(tmp_path, pdf_reader=FakePdfReader())
    assert deps.blobs is not None
    item, _ = await capture_file(
        session,
        user_id=user.id,
        kind=SourceKind.TELEGRAM,
        data=PDF_BYTES,
        filename="../../etc/Q3 report.pdf",
        blobs=deps.blobs,
    )
    note = await process_item(session, item.id, deps)
    assert note.title == "Quarterly report"
    assert note.source_path is not None
    assert note.source_path.startswith("uploads/") and note.source_path.endswith("-Q3 report.pdf")


async def test_fetch_failure_marks_item_failed_with_readable_error(
    session: AsyncSession,
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    tmp_path: Path,
) -> None:
    item, _ = await capture_url(
        session, user_id=user.id, kind=SourceKind.MANUAL, url="https://x.test/down"
    )
    await session.commit()
    deps = deps_with(
        tmp_path,
        url_fetcher=FakeFetcher(error="The page could not be fetched (url_not_accessible)."),
    )
    with pytest.raises(ExtractionError):
        await process_one(sessionmaker, item.id, deps)
    await session.refresh(item)
    assert item.status is ItemStatus.FAILED
    assert item.error is not None and "url_not_accessible" in item.error
    assert await session.scalar(select(Note).where(Note.item_id == item.id)) is None


# --- Claude extractors with a stub client -----------------------------------------------


@dataclass
class StubBlock:
    type: str
    text: str = ""
    content: dict[str, Any] | None = None

    def model_dump(self, mode: str = "json") -> dict[str, Any]:
        return {"type": self.type, "text": self.text, "content": self.content}


@dataclass
class StubMessage:
    content: list[StubBlock]
    stop_reason: str = "end_turn"


class StubStream:
    def __init__(self, message: StubMessage) -> None:
        self.message = message

    async def __aenter__(self) -> StubStream:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def get_final_message(self) -> StubMessage:
        return self.message


@dataclass
class StubMessages:
    message: StubMessage
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def create(self, **kwargs: Any) -> StubMessage:
        self.calls.append(kwargs)
        return self.message

    def stream(self, **kwargs: Any) -> StubStream:
        self.calls.append(kwargs)
        return StubStream(self.message)


@dataclass
class StubClient:
    messages: StubMessages


def fetch_result(content: dict[str, Any]) -> StubMessage:
    return StubMessage(
        [
            StubBlock("server_tool_use"),
            StubBlock("web_fetch_tool_result", content=content),
            StubBlock("text", text="done"),
        ]
    )


async def test_claude_fetcher_returns_fetched_text_untouched() -> None:
    client = StubClient(
        StubMessages(
            fetch_result(
                {
                    "type": "web_fetch_result",
                    "url": "https://blog.test/pg",
                    "retrieved_at": "2026-12-20T10:00:00Z",
                    "content": {
                        "type": "document",
                        "title": "Scaling",
                        "source": {"type": "text", "media_type": "text/plain", "data": "Body."},
                    },
                }
            )
        )
    )
    fetcher = ClaudeUrlFetcher(client, "claude-haiku-5-5", 60_000)  # type: ignore[arg-type]
    doc = await fetcher.fetch("https://blog.test/pg")
    assert (doc.title, doc.markdown) == ("Scaling", "Body.")
    assert doc.fetched_at == datetime(2026, 12, 20, 10, tzinfo=UTC)
    tool = client.messages.calls[0]["tools"][0]
    assert tool["type"] == "web_fetch_20260318" and tool["max_uses"] == 1
    assert tool["allowed_callers"] == ["direct"]
    assert "https://blog.test/pg" in client.messages.calls[0]["messages"][0]["content"]


async def test_claude_fetcher_reports_fetch_errors_and_pdfs() -> None:
    err = StubClient(
        StubMessages(
            fetch_result({"type": "web_fetch_tool_result_error", "error_code": "url_not_allowed"})
        )
    )
    with pytest.raises(ExtractionError, match="url_not_allowed"):
        await ClaudeUrlFetcher(err, "m", 1000).fetch("https://x.test")  # type: ignore[arg-type]

    pdf = StubClient(
        StubMessages(
            fetch_result(
                {
                    "type": "web_fetch_result",
                    "content": {
                        "type": "document",
                        "source": {
                            "type": "base64",
                            "media_type": "application/pdf",
                            "data": base64.b64encode(PDF_BYTES).decode(),
                        },
                    },
                }
            )
        )
    )
    doc = await ClaudeUrlFetcher(pdf, "m", 1000).fetch("https://x.test/a.pdf")  # type: ignore[arg-type]
    assert doc.pdf_bytes == PDF_BYTES


async def test_claude_pdf_reader_sends_document_and_enforces_page_cap() -> None:
    client = StubClient(StubMessages(StubMessage([StubBlock("text", text="# Title\n\nText")])))
    reader = ClaudePdfReader(client, "claude-haiku-5-5", max_pages=1)  # type: ignore[arg-type]
    doc = await reader.read(PDF_BYTES, "a.pdf")
    assert doc.markdown == "# Title\n\nText"
    sent = client.messages.calls[0]["messages"][0]["content"][0]
    assert sent["type"] == "document" and sent["source"]["media_type"] == "application/pdf"
    assert sent["title"] == "a.pdf"

    two_pages = PDF_BYTES + b"\n4 0 obj << /Type /Page >>"
    with pytest.raises(ExtractionError, match="limit is 1"):
        await reader.read(two_pages, "b.pdf")
    with pytest.raises(ExtractionError, match="not a PDF"):
        await reader.read(b"hello", "c.pdf")


def test_count_pdf_pages_ignores_the_pages_tree() -> None:
    assert count_pdf_pages(PDF_BYTES) == 1


async def test_blob_keys_cannot_escape_the_store(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path)
    with pytest.raises(ValueError):
        await store.read("../secret")


async def test_typed_captures_are_titled_by_their_first_line(
    session: AsyncSession, user: User, tmp_path: Path
) -> None:
    from brainos.memory.write import capture_text

    item, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.TELEGRAM,
        text="Idea: build a bird box for the kestrels\n\nNear the shed.",
        external_ref="telegram:42:7",
    )
    note = await process_item(session, item.id, deps_with(tmp_path))
    assert note.title == "Idea: build a bird box for the kestrels"
    assert note.source_path == "telegram:42:7"


def test_only_transient_errors_are_retried() -> None:
    import anthropic

    from brainos.jobs.tasks import TRANSIENT_ERRORS
    from brainos.memory.write import CaptureError

    assert anthropic.RateLimitError in TRANSIENT_ERRORS
    for permanent in (ExtractionError, CaptureError, ValueError):
        assert not any(issubclass(permanent, t) for t in TRANSIENT_ERRORS)
