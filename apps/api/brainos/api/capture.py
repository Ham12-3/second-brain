"""Capture endpoints (text, links, files) and the inbox (list + retry).

Capture only stores the raw item and queues processing; the write path runs in the worker.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select

from brainos.api.auth import CurrentUser
from brainos.config import Settings
from brainos.db.enums import ItemStatus, SourceKind
from brainos.db.models import Item, Note, Source
from brainos.memory.write import (
    PDF,
    URL,
    CaptureError,
    capture_file,
    capture_text,
    capture_url,
)
from brainos.storage import LocalBlobStore

router = APIRouter(tags=["capture"])

Enqueue = Callable[[uuid.UUID], Awaitable[None]]
CaptureKind = Literal["manual", "telegram", "mcp"]
MAX_TEXT_CHARS = 200_000
STUCK_AFTER = timedelta(minutes=10)
_ONLY_URL = re.compile(r"^\s*(https?://\S+)\s*$")


class CaptureResult(BaseModel):
    item_id: uuid.UUID
    status: ItemStatus
    content_type: str
    created: bool  # False when the same content was already captured


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT_CHARS)
    kind: CaptureKind = "manual"
    external_ref: str | None = Field(default=None, max_length=500)


class UrlIn(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    kind: CaptureKind = "manual"


async def _queue(request: Request, item: Item, created: bool) -> CaptureResult:
    if created:
        enqueue: Enqueue = request.app.state.enqueue
        await enqueue(item.id)
    return CaptureResult(
        item_id=item.id, status=item.status, content_type=item.content_type, created=created
    )


@router.post("/capture/text", response_model=CaptureResult, status_code=201)
async def capture_text_route(body: TextIn, request: Request, user: CurrentUser) -> CaptureResult:
    kind = SourceKind(body.kind)
    async with request.app.state.db.sessionmaker() as session:
        try:
            if match := _ONLY_URL.match(body.text):
                # A message that is just a link is saved as a link (the page is fetched).
                item, created = await capture_url(
                    session, user_id=user.id, kind=kind, url=match.group(1)
                )
            else:
                item, created = await capture_text(
                    session,
                    user_id=user.id,
                    kind=kind,
                    text=body.text,
                    external_ref=body.external_ref,
                )
        except CaptureError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await session.commit()
    return await _queue(request, item, created)


@router.post("/capture/url", response_model=CaptureResult, status_code=201)
async def capture_url_route(body: UrlIn, request: Request, user: CurrentUser) -> CaptureResult:
    async with request.app.state.db.sessionmaker() as session:
        try:
            item, created = await capture_url(
                session, user_id=user.id, kind=SourceKind(body.kind), url=body.url
            )
        except CaptureError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await session.commit()
    return await _queue(request, item, created)


@router.post("/capture/file", response_model=CaptureResult, status_code=201)
async def capture_file_route(
    request: Request,
    user: CurrentUser,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
    kind: CaptureKind = "manual",
    content_length: Annotated[int | None, Header()] = None,
) -> CaptureResult:
    """Upload a file as the raw request body (no multipart), with `?filename=`."""
    settings: Settings = request.app.state.settings
    limit = settings.max_upload_mb * 1024 * 1024
    too_big = HTTPException(
        status.HTTP_413_CONTENT_TOO_LARGE,
        f"Files are limited to {settings.max_upload_mb} MB",
    )
    if content_length is not None and content_length > limit:
        raise too_big
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_big
        chunks.append(chunk)
    data = b"".join(chunks)
    if not data:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "The file is empty")

    blobs: LocalBlobStore = request.app.state.blobs
    async with request.app.state.db.sessionmaker() as session:
        try:
            item, created = await capture_file(
                session,
                user_id=user.id,
                kind=SourceKind(kind),
                data=data,
                filename=filename,
                blobs=blobs,
            )
        except CaptureError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        await session.commit()
    return await _queue(request, item, created)


class InboxItem(BaseModel):
    id: uuid.UUID
    status: ItemStatus
    kind: SourceKind
    content_type: str
    label: str
    captured_at: datetime
    processed_at: datetime | None
    attempts: int
    error: str | None
    note_id: uuid.UUID | None
    note_title: str | None
    retryable: bool


def _label(item: Item, source: Source, note_title: str | None) -> str:
    if note_title:
        return note_title
    meta: dict[str, Any] = source.metadata_ or {}
    if item.content_type == PDF:
        return str(meta.get("filename") or "PDF")
    if item.content_type == URL:
        return item.raw_text or "Link"
    first = next(
        (line.strip("# ").strip() for line in (item.raw_text or "").splitlines() if line.strip()),
        "",
    )
    return (first[:80] + "…") if len(first) > 80 else (first or "Untitled")


def _retryable(item: Item, now: datetime) -> bool:
    if item.status in (ItemStatus.FAILED, ItemStatus.INBOX):
        return True
    return item.status is ItemStatus.PROCESSING and now - item.updated_at > STUCK_AFTER


StatusFilter = Literal["all", "inbox", "processing", "failed", "processed"]


@router.get("/inbox", response_model=list[InboxItem])
async def list_inbox(
    request: Request,
    user: CurrentUser,
    status_filter: Annotated[StatusFilter, Query(alias="status")] = "all",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[InboxItem]:
    now = datetime.now(UTC)
    query = (
        select(Item, Source, Note.id, Note.title)
        .join(Source, Source.id == Item.source_id)
        .outerjoin(Note, (Note.item_id == Item.id) & Note.deleted_at.is_(None))
        .where(Item.user_id == user.id)
        .order_by(Item.captured_at.desc())
        .limit(limit)
    )
    if status_filter != "all":
        query = query.where(Item.status == ItemStatus(status_filter))
    async with request.app.state.db.sessionmaker() as session:
        rows = (await session.execute(query)).all()
    return [
        InboxItem(
            id=item.id,
            status=item.status,
            kind=source.kind,
            content_type=item.content_type,
            label=_label(item, source, note_title),
            captured_at=item.captured_at,
            processed_at=item.processed_at,
            attempts=item.attempts,
            error=item.error,
            note_id=note_id,
            note_title=note_title,
            retryable=_retryable(item, now),
        )
        for item, source, note_id, note_title in rows
    ]


@router.post("/inbox/{item_id}/retry", response_model=CaptureResult)
async def retry_item(item_id: uuid.UUID, request: Request, user: CurrentUser) -> CaptureResult:
    async with request.app.state.db.sessionmaker() as session:
        item = await session.scalar(
            select(Item).where(Item.id == item_id, Item.user_id == user.id).with_for_update()
        )
        if item is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Item not found")
        if not _retryable(item, datetime.now(UTC)):
            raise HTTPException(status.HTTP_409_CONFLICT, f"Item is {item.status.value}")
        item.status = ItemStatus.INBOX
        item.error = None
        await session.commit()
    enqueue: Enqueue = request.app.state.enqueue
    await enqueue(item.id)
    return CaptureResult(
        item_id=item.id, status=ItemStatus.INBOX, content_type=item.content_type, created=False
    )
