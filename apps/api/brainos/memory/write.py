"""The write path: capture raw content, then turn it into notes, links and chunks.

Capture is cheap and idempotent (content hash). Processing is slow and runs in a worker;
it can be retried safely: a note is upserted by its source path, and its chunks and links
are replaced wholesale.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit

import yaml
from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.config import Settings
from brainos.db.enums import EditedBy, ItemStatus, ParaBucket, SourceKind
from brainos.db.models import Chunk, Item, Note, NoteLink, NoteRevision, Source, User
from brainos.ingest.chunking import chunk_markdown
from brainos.ingest.enrich import ClaudeEnricher, Enricher, NoEnricher
from brainos.ingest.extractors import (
    ClaudePdfReader,
    ClaudeUrlFetcher,
    ExtractionError,
    PdfReader,
    UrlFetcher,
)
from brainos.ingest.markdown import ParsedNote, clean_text, first_line_title, parse_markdown
from brainos.ingest.summarise import ClaudeSummariser, ExtractiveSummariser, Summariser
from brainos.logs import redact
from brainos.memory.embeddings import Embedder, embedding_text, get_embedder
from brainos.memory.organiser import ClaudeOrganiser, Organiser
from brainos.storage import LocalBlobStore

MARKDOWN = "text/markdown"
PLAIN_TEXT = "text/plain"
URL = "text/uri-list"
PDF = "application/pdf"
TEXT_TYPES = {MARKDOWN, PLAIN_TEXT}
MAX_URL_LENGTH = 250  # web fetch limit


class CaptureError(ValueError):
    """Bad input at capture time; the message is safe to show the user."""


@dataclass(frozen=True)
class WriteDeps:
    embedder: Embedder | None  # None: no vectors (the default, ADR 0006)
    summariser: Summariser
    enricher: Enricher = field(default_factory=NoEnricher)
    chunk_max_tokens: int = 350
    url_fetcher: UrlFetcher | None = None
    pdf_reader: PdfReader | None = None
    blobs: LocalBlobStore | None = None
    organiser: Organiser | None = None


def build_write_deps(settings: Settings) -> WriteDeps:
    summariser: Summariser = ExtractiveSummariser()
    enricher: Enricher = NoEnricher()
    url_fetcher: UrlFetcher | None = None
    pdf_reader: PdfReader | None = None
    organiser: Organiser | None = None
    if settings.fast_model:
        from brainos.agent.llm_client import anthropic_client

        client = anthropic_client(settings)
        if settings.summarise_on_ingest:
            summariser = ClaudeSummariser(client, settings.fast_model)
        if settings.enrich_on_ingest:
            enricher = ClaudeEnricher(client, settings.fast_model)
        url_fetcher = ClaudeUrlFetcher(client, settings.fast_model, settings.url_max_content_tokens)
        pdf_reader = ClaudePdfReader(client, settings.fast_model, settings.pdf_max_pages)
        if settings.organise_on_ingest:
            organiser = ClaudeOrganiser(client, settings.organiser_model or settings.fast_model)
    return WriteDeps(
        embedder=get_embedder(settings),
        summariser=summariser,
        enricher=enricher,
        chunk_max_tokens=settings.chunk_max_tokens,
        url_fetcher=url_fetcher,
        pdf_reader=pdf_reader,
        blobs=LocalBlobStore(settings.blob_dir),
        organiser=organiser,
    )


class NoOwnerError(RuntimeError):
    pass


async def get_owner(session: AsyncSession) -> User:
    """Single-user mode: the first account created is the owner."""
    user = await session.scalar(select(User).order_by(User.created_at, User.id).limit(1))
    if user is None:
        raise NoOwnerError("No user yet. Run: uv run brainos create-user --email you@example.com")
    return user


def content_hash(text: str) -> str:
    return hashlib.sha256(clean_text(text).encode()).hexdigest()


def slugify(text: str, max_length: int = 120) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug[:max_length] or "note"


async def capture_text(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: SourceKind,
    text: str,
    external_ref: str | None = None,
    content_type: str = "text/markdown",
    metadata: dict[str, Any] | None = None,
) -> tuple[Item, bool]:
    """Store raw content in the inbox. Returns (item, created); duplicates are not re-stored."""
    digest = content_hash(text)
    existing = await session.scalar(
        select(Item).where(Item.user_id == user_id, Item.content_hash == digest)
    )
    if existing is not None:
        return existing, False
    source = Source(user_id=user_id, kind=kind, external_ref=external_ref, metadata_=metadata or {})
    session.add(source)
    await session.flush()
    item = Item(
        user_id=user_id,
        source_id=source.id,
        content_type=content_type,
        raw_text=text,
        content_hash=digest,
    )
    session.add(item)
    await session.flush()
    return item, True


def validate_url(url: str) -> str:
    url = url.strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CaptureError("Only http(s) links can be saved.")
    if len(url) > MAX_URL_LENGTH:
        raise CaptureError(f"Links longer than {MAX_URL_LENGTH} characters can't be fetched.")
    return url


async def capture_url(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: SourceKind,
    url: str,
    metadata: dict[str, Any] | None = None,
) -> tuple[Item, bool]:
    url = validate_url(url)
    return await capture_text(
        session,
        user_id=user_id,
        kind=kind,
        text=url,
        external_ref=url,
        content_type=URL,
        metadata=metadata,
    )


async def capture_file(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: SourceKind,
    data: bytes,
    filename: str,
    blobs: LocalBlobStore,
    metadata: dict[str, Any] | None = None,
) -> tuple[Item, bool]:
    """Store an uploaded file. PDFs go to blob storage; text and markdown are stored inline."""
    name = PurePosixPath(filename.replace("\\", "/")).name or "upload"
    suffix = PurePosixPath(name).suffix.lower()
    digest = LocalBlobStore.digest(data)
    # A unique path per content, so two different files with the same name don't collide.
    external_ref = f"uploads/{digest[:12]}-{name}"
    meta = {"filename": name, "size": len(data), **(metadata or {})}

    if suffix in (".md", ".markdown", ".txt"):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise CaptureError("Text files must be UTF-8.") from exc
        return await capture_text(
            session,
            user_id=user_id,
            kind=kind,
            text=text,
            external_ref=external_ref,
            content_type=MARKDOWN if suffix != ".txt" else PLAIN_TEXT,
            metadata=meta,
        )
    if suffix != ".pdf" and not data.startswith(b"%PDF"):
        raise CaptureError("Only PDF, markdown and text files can be saved for now.")
    if not data.startswith(b"%PDF"):
        raise CaptureError("That file is not a valid PDF.")

    existing = await session.scalar(
        select(Item).where(Item.user_id == user_id, Item.content_hash == digest)
    )
    if existing is not None:
        return existing, False
    key = await blobs.save(data, "pdf")
    source = Source(user_id=user_id, kind=kind, external_ref=external_ref, metadata_=meta)
    session.add(source)
    await session.flush()
    item = Item(
        user_id=user_id,
        source_id=source.id,
        content_type=PDF,
        blob_path=key,
        content_hash=digest,
    )
    session.add(item)
    await session.flush()
    return item, True


def compose_markdown(
    body: str, *, title: str | None, source_url: str | None, date: datetime | None
) -> str:
    """Markdown with frontmatter for content that didn't start as a note."""
    front: dict[str, str] = {}
    if title:
        front["title"] = title.strip()
    if source_url:
        front["source"] = source_url
    if date:
        front["date"] = date.date().isoformat()
    header = (
        f"---\n{yaml.safe_dump(front, allow_unicode=True, sort_keys=False)}---\n\n" if front else ""
    )
    return header + body.strip() + "\n"


async def _item_markdown(item: Item, source: Source, deps: WriteDeps) -> str:
    """The markdown the write path should parse for this item."""
    if item.content_type in TEXT_TYPES:
        return item.raw_text or ""
    if item.content_type == URL:
        if deps.url_fetcher is None:
            raise ExtractionError("Link fetching is not configured (FAST_MODEL is not set).")
        url = item.raw_text or ""
        doc = await deps.url_fetcher.fetch(url)
        if doc.pdf_bytes is not None:
            if deps.pdf_reader is None or deps.blobs is None:
                raise ExtractionError("PDF reading is not configured.")
            item.blob_path = await deps.blobs.save(doc.pdf_bytes, "pdf")
            pdf = await deps.pdf_reader.read(doc.pdf_bytes, doc.title)
            return compose_markdown(pdf.markdown, title=None, source_url=url, date=doc.fetched_at)
        return compose_markdown(
            doc.markdown, title=doc.title or url, source_url=url, date=doc.fetched_at
        )
    if item.content_type == PDF:
        if deps.pdf_reader is None or deps.blobs is None or item.blob_path is None:
            raise ExtractionError("PDF reading is not configured.")
        data = await deps.blobs.read(item.blob_path)
        filename = (source.metadata_ or {}).get("filename")
        doc = await deps.pdf_reader.read(data, filename)
        return compose_markdown(doc.markdown, title=None, source_url=None, date=None)
    raise ExtractionError(f"Unsupported content type: {item.content_type}")


async def _upsert_note(
    session: AsyncSession, item: Item, source: Source, parsed: ParsedNote, deps: WriteDeps
) -> Note:
    note: Note | None = None
    if source.external_ref:
        note = await session.scalar(
            select(Note).where(
                Note.user_id == item.user_id,
                Note.source_path == source.external_ref,
                Note.deleted_at.is_(None),
            )
        )
    summary = await deps.summariser.summarise(parsed.title, parsed.body)
    if note is None:
        note = Note(
            user_id=item.user_id,
            item_id=item.id,
            title=parsed.title,
            slug=slugify(parsed.title),
            body=parsed.body,
            summary=summary,
            source_path=source.external_ref,
            occurred_at=parsed.occurred_at,
        )
        session.add(note)
        await session.flush()
        return note

    # Keep the previous version before changing anything.
    session.add(
        NoteRevision(
            user_id=note.user_id,
            note_id=note.id,
            revision=note.revision,
            title=note.title,
            body=note.body,
            summary=note.summary,
            para_bucket=note.para_bucket,
            edited_by=EditedBy.IMPORT,
        )
    )
    note.item_id = item.id
    note.title = parsed.title
    note.slug = slugify(parsed.title)
    note.body = parsed.body
    note.summary = summary
    note.occurred_at = parsed.occurred_at
    note.revision += 1
    await session.flush()
    return note


async def _replace_chunks(session: AsyncSession, note: Note, deps: WriteDeps) -> int:
    await session.execute(delete(Chunk).where(Chunk.note_id == note.id))
    drafts = chunk_markdown(note.title, note.body, max_tokens=deps.chunk_max_tokens)
    if not drafts:
        return 0
    enrichment = await deps.enricher.enrich(note.title, note.body, drafts)
    vectors: list[list[float] | None] = [None] * len(drafts)
    if deps.embedder is not None:
        vectors = list(
            await deps.embedder.embed([embedding_text(d.context, d.content) for d in drafts])
        )
    session.add_all(
        Chunk(
            user_id=note.user_id,
            note_id=note.id,
            ordinal=d.ordinal,
            context=d.context,
            content=d.content,
            enrichment=enrichment.get(d.ordinal, ""),
            token_count=d.token_count,
            embedding=vector,
            embedding_model=deps.embedder.model if deps.embedder is not None else None,
        )
        for d, vector in zip(drafts, vectors, strict=True)
    )
    await session.flush()
    return len(drafts)


def _link_keys(note: Note) -> list[str]:
    keys = [note.title.lower()]
    if note.source_path:
        keys.append(PurePosixPath(note.source_path).stem.lower())
    return keys


async def _replace_links(session: AsyncSession, note: Note, parsed: ParsedNote) -> None:
    await session.execute(delete(NoteLink).where(NoteLink.from_note_id == note.id))
    for target in parsed.wikilinks:
        stem_match = func.lower(func.regexp_replace(Note.source_path, r"^.*/|\.md$", "", "g"))
        target_id = await session.scalar(
            select(Note.id)
            .where(
                Note.user_id == note.user_id,
                Note.deleted_at.is_(None),
                Note.id != note.id,
                or_(func.lower(Note.title) == target.lower(), stem_match == target.lower()),
            )
            .limit(1)
        )
        session.add(
            NoteLink(
                user_id=note.user_id,
                from_note_id=note.id,
                to_note_id=target_id,
                target_text=target,
            )
        )
    # Links written before this note existed can now be resolved.
    await session.execute(
        update(NoteLink)
        .where(
            NoteLink.user_id == note.user_id,
            NoteLink.to_note_id.is_(None),
            func.lower(NoteLink.target_text).in_(_link_keys(note)),
            NoteLink.from_note_id != note.id,
        )
        .values(to_note_id=note.id)
    )
    await session.flush()


async def process_item(session: AsyncSession, item_id: uuid.UUID, deps: WriteDeps) -> Note:
    """Turn an inbox item into a note with links and embedded chunks. Caller commits."""
    item = await session.get(Item, item_id, with_for_update=True)
    if item is None:
        raise LookupError(f"item {item_id} not found")
    source = await session.get(Source, item.source_id)
    assert source is not None

    item.status = ItemStatus.PROCESSING
    item.attempts += 1
    await session.flush()

    markdown = await _item_markdown(item, source, deps)
    path = source.external_ref or "untitled.md"
    # Files are named by their path; typed captures (web, Telegram) by their first line.
    is_file = path.lower().endswith((".md", ".markdown", ".txt"))
    fallback = None if is_file else first_line_title(markdown)
    parsed = parse_markdown(markdown, path if is_file else "untitled.md", fallback)
    note = await _upsert_note(session, item, source, parsed, deps)
    await _replace_links(session, note, parsed)
    await _replace_chunks(session, note, deps)

    item.status = ItemStatus.PROCESSED
    item.processed_at = datetime.now(UTC)
    item.error = None
    await session.flush()
    return note


async def mark_failed(session: AsyncSession, item_id: uuid.UUID, error: BaseException) -> None:
    """Record a processing failure (in its own transaction, after the work rolled back)."""
    message = redact(f"{type(error).__name__}: {error}")[:2000]
    await session.execute(
        update(Item)
        .where(Item.id == item_id)
        .values(
            status=ItemStatus.FAILED,
            error=message,
            attempts=Item.attempts + 1,
        )
    )


async def reindex_note(session: AsyncSession, note: Note, deps: WriteDeps) -> None:
    """Rebuild a note's links and chunks from its current body (after an edit)."""
    parsed = parse_markdown(note.body, note.source_path or "untitled.md", note.title)
    await _replace_links(session, note, parsed)
    await _replace_chunks(session, note, deps)


async def edit_note(
    session: AsyncSession,
    note: Note,
    *,
    title: str | None = None,
    body: str | None = None,
    para_bucket: ParaBucket | None = None,
    para_ref: str | None = None,
) -> bool:
    """Apply a user edit, keeping the previous version. Returns True if the text changed
    (the caller should then re-index and re-organise the note)."""
    text_changed = (title is not None and title.strip() != note.title) or (
        body is not None and clean_text(body) != clean_text(note.body)
    )
    para_changed = para_bucket is not None or para_ref is not None
    if not text_changed and not para_changed:
        return False
    session.add(
        NoteRevision(
            user_id=note.user_id,
            note_id=note.id,
            revision=note.revision,
            title=note.title,
            body=note.body,
            summary=note.summary,
            para_bucket=note.para_bucket,
            edited_by=EditedBy.USER,
        )
    )
    note.revision += 1
    if title is not None and title.strip():
        note.title = title.strip()
        note.slug = slugify(note.title)
    if body is not None:
        note.body = clean_text(body)
    if para_bucket is not None:
        note.para_bucket = para_bucket
        note.para_locked = True  # the organiser leaves a hand-set bucket alone
    if para_ref is not None:
        note.para_ref = para_ref.strip() or None
        note.para_locked = True
    await session.flush()
    return text_changed
