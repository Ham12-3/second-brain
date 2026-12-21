from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.models import User
from brainos.export import MANIFEST, ExportError, export_markdown, safe_name
from brainos.memory.graph import apply_organised
from brainos.memory.write import WriteDeps
from tests.test_organise import ent, note, organised


async def seed(session: AsyncSession, user: User, deps: WriteDeps) -> None:
    a = await note(session, user, deps, "a.md", "---\ndate: 2026-04-14\n---\n# Steering\n\nMoved.")
    b = await note(session, user, deps, "b.md", "# GP visit\n\n138/88")
    c = await note(session, user, deps, "c.md", "# Sourdough\n\n500 g flour")
    await note(session, user, deps, "d.md", "# Loose thought\n\nhmm")
    e = await note(session, user, deps, "e.md", "# Steering\n\nA second note with the same title.")
    project = {"para": {"bucket": "project", "ref": "Atlas: Phase 1"}}
    await apply_organised(session, a, organised(**project, entities=[ent("Priya Shah")]), "v")
    await apply_organised(session, e, organised(**project), "v")
    await apply_organised(session, b, organised(para={"bucket": "area", "ref": "Health"}), "v")
    await apply_organised(session, c, organised(para={"bucket": "resource", "ref": ""}), "v")


async def test_export_writes_para_folders_with_frontmatter(
    tmp_path: Path, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    await seed(session, user, write_deps)
    out = tmp_path / "export"
    report = await export_markdown(session, user.id, out)

    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.md"))
    assert files[0] == "Areas/Health/GP visit.md"
    assert "Projects/Atlas- Phase 1/Steering.md" in files  # ':' made safe
    assert any(f.startswith("Projects/Atlas- Phase 1/Steering (") for f in files)  # collision
    assert "Resources/Sourdough.md" in files and "Unsorted/Loose thought.md" in files
    assert report.written == 5

    text = (out / "Projects/Atlas- Phase 1/Steering.md").read_text()
    front = yaml.safe_load(text.split("---")[1])
    assert front["para"] == "project" and front["para_ref"] == "Atlas: Phase 1"
    assert front["date"] == "2026-04-14" and front["entities"] == ["Atlas: Phase 1", "Priya Shah"]
    assert front["id"] and text.rstrip().endswith("Moved.")
    assert json.loads((out / MANIFEST).read_text())["files"] == report.files


async def test_reexport_replaces_only_its_own_files(
    tmp_path: Path, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    await seed(session, user, write_deps)
    out = tmp_path / "export"
    await export_markdown(session, user.id, out)
    (out / "my own notes.txt").write_text("keep me")
    again = await export_markdown(session, user.id, out)
    assert again.removed == 5 and again.written == 5
    assert (out / "my own notes.txt").read_text() == "keep me"


async def test_refuses_a_folder_it_did_not_create(
    tmp_path: Path, session: AsyncSession, user: User
) -> None:
    (tmp_path / "important.doc").write_text("x")
    with pytest.raises(ExportError, match="not empty"):
        await export_markdown(session, user.id, tmp_path)
    assert (tmp_path / "important.doc").exists()


def test_safe_name() -> None:
    assert safe_name('a/b\\c:d*e?"f<g>h|i') == "a-b-c-d-e--f-g-h-i"
    assert safe_name("  ..hidden.  ") == "hidden"
    assert safe_name("") == "untitled"
