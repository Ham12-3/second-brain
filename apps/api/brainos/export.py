"""Markdown export: one file per note, in PARA folders, readable and editable by hand.

Layout: Projects/<project>/, Areas/<area>/, Resources/[<topic>/], Archive/, Unsorted/.
Each file has YAML frontmatter with the note id, so a later import can match edits back
(two-way sync is not built yet; ADR 0007 / Phase 3 notes).

Re-exporting into the same folder replaces only the files the previous export wrote (listed
in `.brainos-export.json`). The exporter refuses to write into a non-empty folder it did not
create, so it can never overwrite unrelated files.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.enums import ParaBucket
from brainos.db.models import Entity, Note, NoteEntity

MANIFEST = ".brainos-export.json"
FOLDERS = {
    ParaBucket.PROJECT: "Projects",
    ParaBucket.AREA: "Areas",
    ParaBucket.RESOURCE: "Resources",
    ParaBucket.ARCHIVE: "Archive",
    None: "Unsorted",
}


class ExportError(RuntimeError):
    pass


@dataclass
class ExportReport:
    root: Path
    written: int = 0
    removed: int = 0
    files: list[str] = field(default_factory=list)


def safe_name(name: str, fallback: str = "untitled", max_length: int = 80) -> str:
    """A file/folder name safe on macOS, Linux and Windows."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", name).strip().strip(".")
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned[:max_length].rstrip() or fallback


def note_markdown(note: Note, entity_names: list[str]) -> str:
    front: dict[str, object] = {
        "id": str(note.id),
        "title": note.title,
        "para": note.para_bucket.value if note.para_bucket else None,
        "para_ref": note.para_ref,
        "date": (note.occurred_at or note.created_at).date().isoformat(),
        "source": note.source_path,
        "summary": note.summary,
        "entities": entity_names or None,
        "revision": note.revision,
        "updated": note.updated_at.isoformat(timespec="seconds"),
    }
    front = {k: v for k, v in front.items() if v not in (None, "", [])}
    header = yaml.safe_dump(front, allow_unicode=True, sort_keys=False, width=100)
    return f"---\n{header}---\n\n{note.body.strip()}\n"


def _relative_path(note: Note) -> Path:
    folder = Path(FOLDERS[note.para_bucket])
    if note.para_ref and note.para_bucket in (
        ParaBucket.PROJECT,
        ParaBucket.AREA,
        ParaBucket.RESOURCE,
    ):
        folder = folder / safe_name(note.para_ref)
    return folder / f"{safe_name(note.title)}.md"


def _check_root(root: Path) -> list[str]:
    """Return the files a previous export wrote here (to replace), or refuse."""
    if not root.exists():
        return []
    if not root.is_dir():
        raise ExportError(f"{root} is not a folder")
    manifest = root / MANIFEST
    if manifest.exists():
        data = json.loads(manifest.read_text("utf-8"))
        return [str(p) for p in data.get("files", [])]
    if any(root.iterdir()):
        raise ExportError(
            f"{root} is not empty and wasn't created by a BrainOS export. Choose an empty folder."
        )
    return []


async def export_markdown(session: AsyncSession, user_id: uuid.UUID, root: Path) -> ExportReport:
    notes = (
        await session.scalars(
            select(Note)
            .where(Note.user_id == user_id, Note.deleted_at.is_(None))
            # Oldest first, so an older note keeps the plain file name when titles collide.
            .order_by(func.coalesce(Note.occurred_at, Note.created_at), Note.id)
        )
    ).all()
    names: dict[uuid.UUID, list[str]] = {}
    for note_id, name in await session.execute(
        select(NoteEntity.note_id, Entity.name)
        .join(Entity, Entity.id == NoteEntity.entity_id)
        .where(NoteEntity.user_id == user_id, Entity.deleted_at.is_(None))
        .order_by(Entity.name)
    ):
        names.setdefault(note_id, []).append(name)
    entries = [(_relative_path(n), note_markdown(n, names.get(n.id, [])), str(n.id)) for n in notes]
    # File IO runs in a thread so the event loop stays free.
    return await asyncio.to_thread(write_export, root, entries)


def write_export(root: Path, entries: list[tuple[Path, str, str]]) -> ExportReport:
    root = root.expanduser().resolve()
    previous = _check_root(root)
    report = ExportReport(root=root)

    # Remove what the last export wrote (only those files), then write afresh.
    for old_file in previous:
        target = (root / old_file).resolve()
        if target.is_relative_to(root) and target.is_file():
            target.unlink()
            report.removed += 1
    if root.exists():
        for folder in sorted((p for p in root.rglob("*") if p.is_dir()), reverse=True):
            if not any(folder.iterdir()):
                folder.rmdir()

    used: set[str] = set()
    for rel, content, note_id in entries:
        if str(rel).casefold() in used:
            rel = rel.with_name(f"{rel.stem} ({note_id[:8]}).md")
        used.add(str(rel).casefold())
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        report.files.append(rel.as_posix())
        report.written += 1

    root.mkdir(parents=True, exist_ok=True)
    (root / MANIFEST).write_text(
        json.dumps(
            {"exported_at": datetime.now(UTC).isoformat(timespec="seconds"), "files": report.files},
            indent=2,
        ),
        encoding="utf-8",
    )
    return report
