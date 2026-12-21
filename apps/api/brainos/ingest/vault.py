"""Import a folder of markdown notes (e.g. an Obsidian vault)."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.db.enums import SourceKind
from brainos.memory.write import WriteDeps, capture_text, mark_failed, process_item

SKIP_DIRS = {".obsidian", ".trash", ".git", "node_modules", ".stfolder"}


@dataclass
class ImportReport:
    found: int = 0
    captured: int = 0
    duplicates: int = 0
    processed: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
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

    for item_id in report.item_ids:
        if enqueue is not None:
            await enqueue(item_id)
            continue
        assert deps is not None
        await process_one(sessionmaker, item_id, deps, report)
    return report


async def process_one(
    sessionmaker: async_sessionmaker[AsyncSession],
    item_id: uuid.UUID,
    deps: WriteDeps,
    report: ImportReport | None = None,
) -> None:
    """Process one item in its own transaction; record failure without losing the item."""
    async with sessionmaker() as session:
        try:
            await process_item(session, item_id, deps)
            await session.commit()
            if report is not None:
                report.processed += 1
        except Exception as exc:
            await session.rollback()
            async with sessionmaker() as failure_session:
                await mark_failed(failure_session, item_id, exc)
                await failure_session.commit()
            if report is None:
                raise
            report.failed.append((str(item_id), f"{type(exc).__name__}: {exc}"))
