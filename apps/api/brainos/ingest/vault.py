"""Import a folder of markdown notes (e.g. an Obsidian vault)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.agent import usage_meter
from brainos.db.enums import SourceKind
from brainos.db.models import Item
from brainos.memory.organise import organise_note
from brainos.memory.write import WriteDeps, capture_text, mark_failed, process_item

SKIP_DIRS = {".obsidian", ".trash", ".git", "node_modules", ".stfolder"}


@dataclass
class ImportReport:
    found: int = 0
    captured: int = 0
    duplicates: int = 0
    processed: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    organised: int = 0
    organise_failed: list[tuple[str, str]] = field(default_factory=list)
    item_ids: list[uuid.UUID] = field(default_factory=list)


def iter_markdown_files(root: Path) -> Iterator[Path]:
    for path in sorted(root.rglob("*.md")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS or part.startswith(".") for part in rel.parts[:-1]):
            continue
        if path.is_file():
            yield path


def _list_files(root: Path) -> tuple[Path, list[Path]]:
    resolved = root.resolve()
    return resolved, list(iter_markdown_files(resolved))


async def capture_folder(
    session: AsyncSession, user_id: uuid.UUID, root: Path, report: ImportReport
) -> None:
    # File IO runs in a thread so the event loop stays free (the API may call this too).
    root, paths = await asyncio.to_thread(_list_files, root)
    for path in paths:
        report.found += 1
        rel = path.relative_to(root).as_posix()
        text = await asyncio.to_thread(path.read_text, encoding="utf-8", errors="replace")
        item, created = await capture_text(
            session,
            user_id=user_id,
            kind=SourceKind.VAULT_IMPORT,
            text=text,
            external_ref=rel,
            metadata={"vault_root": root.name},
        )
        if created:
            report.captured += 1
            report.item_ids.append(item.id)
        else:
            report.duplicates += 1


async def import_folder(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    root: Path,
    *,
    deps: WriteDeps | None,
    enqueue: Callable[[uuid.UUID], Awaitable[None]] | None = None,
) -> ImportReport:
    """Capture every note, then either enqueue processing or (deps given) process inline."""
    report = ImportReport()
    async with sessionmaker() as session:
        await capture_folder(session, user_id, root, report)
        await session.commit()

    note_ids: list[uuid.UUID] = []
    for item_id in report.item_ids:
        if enqueue is not None:
            await enqueue(item_id)
            continue
        assert deps is not None
        note_id = await process_one(sessionmaker, item_id, deps, report)
        if note_id is not None:
            note_ids.append(note_id)
    # Organise after everything is filed, one note at a time, so entities resolve consistently.
    if deps is not None and deps.organiser is not None:
        for note_id in note_ids:
            try:
                await organise_one(sessionmaker, note_id, deps)
                report.organised += 1
            except Exception as exc:
                report.organise_failed.append((str(note_id), f"{type(exc).__name__}: {exc}"))
    return report


async def process_one(
    sessionmaker: async_sessionmaker[AsyncSession],
    item_id: uuid.UUID,
    deps: WriteDeps,
    report: ImportReport | None = None,
) -> uuid.UUID | None:
    """Process one item in its own transaction; record failure without losing the item.

    Returns the note id on success (None when the failure was recorded in `report`)."""
    with usage_meter.metering() as calls:
        return await _process_one(sessionmaker, item_id, deps, report, calls)


async def _process_one(
    sessionmaker: async_sessionmaker[AsyncSession],
    item_id: uuid.UUID,
    deps: WriteDeps,
    report: ImportReport | None,
    calls: list[usage_meter.MeteredCall],
) -> uuid.UUID | None:
    async with sessionmaker() as session:
        try:
            note = await process_item(session, item_id, deps)
            note_id = note.id
            usage_meter.save(session, note.user_id, calls, label=f"Process: {note.title}")
            await session.commit()
            if report is not None:
                report.processed += 1
            return note_id
        except Exception as exc:
            await session.rollback()
            async with sessionmaker() as failure_session:
                await mark_failed(failure_session, item_id, exc)
                item = await failure_session.get(Item, item_id)
                if item is not None:  # failed calls still cost money
                    usage_meter.save(
                        failure_session,
                        item.user_id,
                        calls,
                        label=f"Process item {item_id}",
                        error=f"{type(exc).__name__}: {exc}",
                    )
                await failure_session.commit()
            if report is None:
                raise
            report.failed.append((str(item_id), f"{type(exc).__name__}: {exc}"))
            return None


async def organise_one(
    sessionmaker: async_sessionmaker[AsyncSession], note_id: uuid.UUID, deps: WriteDeps
) -> None:
    if deps.organiser is None:
        return
    async with sessionmaker() as session:
        await organise_note(session, note_id, deps.organiser)
        await session.commit()
