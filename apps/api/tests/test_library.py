from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brainos.api.app import create_app
from brainos.config import Settings
from brainos.db.models import Note, User
from brainos.memory.graph import apply_organised
from brainos.memory.write import WriteDeps
from brainos.tools.base import ToolContext, ToolRegistry
from brainos.tools.graph_tools import graph_tools
from tests.test_api import SharedDb
from tests.test_organise import ent, note, organised

TOKEN = "library-service-token-0123456789"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


@dataclass
class World:
    atlas_overview: Note
    steering: Note
    kestrel_call: Note


async def build_world(session: AsyncSession, user: User, deps: WriteDeps) -> World:
    overview = await note(
        session,
        user,
        deps,
        "atlas.md",
        "---\ndate: 2026-01-12\n---\n# Atlas overview\n\nLaunch June.",
    )
    steering = await note(
        session, user, deps, "steer.md", "---\ndate: 2026-04-14\n---\n# Steering\n\nMoved to Sept."
    )
    call = await note(
        session, user, deps, "call.md", "---\ndate: 2026-05-02\n---\n# Kestrel call\n\nFigma."
    )
    atlas = {"para": {"bucket": "project", "ref": "Atlas"}}
    launch = {"subject": "Atlas", "predicate": "launch_date", "valid_from": ""}
    await apply_organised(
        session,
        overview,
        organised(
            **atlas,
            entities=[ent("Ben Okafor", aliases=["Ben"], description="Tech lead.")],
            facts=[{**launch, "value": "2026-06-30"}],
            links=[{"subject": "Ben Okafor", "relation": "works_on", "object": "Atlas"}],
        ),
        "v",
    )
    await apply_organised(
        session,
        steering,
        organised(
            **atlas,
            facts=[{**launch, "value": "2026-09-15"}],
            tasks=[{"title": "Send fortnightly status", "due": "2026-04-28"}],
            episodes=[
                {
                    "kind": "meeting",
                    "title": "Steering",
                    "date": "2026-04-14",
                    "participants": ["Atlas"],
                }
            ],
        ),
        "v",
    )
    await apply_organised(
        session,
        call,
        organised(
            para={"bucket": "project", "ref": "Kestrel"},
            entities=[ent("Marta Silva", aliases=["Marta"])],
            commitments=[
                {
                    "direction": "i_owe",
                    "counterparty": "Marta",
                    "description": "Figma access",
                    "due": "2026-05-08",
                },
            ],
        ),
        "v",
    )
    await session.commit()
    return World(overview, steering, call)


@dataclass
class Harness:
    client: AsyncClient
    reindexed: list[uuid.UUID] = field(default_factory=list)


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
            "service_token": SecretStr(TOKEN),
            "blob_dir": tmp_path,
            "embedding_provider": "none",
        }
    )
    reindexed: list[uuid.UUID] = []

    async def enqueue(item_id: uuid.UUID) -> None:
        return None

    async def reindex(note_id: uuid.UUID) -> None:
        reindexed.append(note_id)

    app = create_app(
        cfg,
        database=SharedDb(sessionmaker, engine),  # type: ignore[arg-type]
        enqueue=enqueue,
        reindex=reindex,
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        yield Harness(client, reindexed)


async def test_notes_by_bucket_ref_and_search(
    harness: Harness, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    c = harness.client
    atlas = (await c.get("/notes?bucket=project&ref=atlas", headers=AUTH)).json()
    assert [n["title"] for n in atlas] == ["Steering", "Atlas overview"]  # newest first
    para = (await c.get("/para", headers=AUTH)).json()
    assert {"bucket": "project", "ref": "Kestrel", "count": 1} in para
    found = (await c.get("/notes?q=figma", headers=AUTH)).json()
    assert [n["id"] for n in found] == [str(world.kestrel_call.id)]
    assert (await c.get("/notes?bucket=unsorted", headers=AUTH)).json() == []


async def test_search_returns_passages_grouped_by_note(
    harness: Harness, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    c = harness.client
    found = (await c.get("/search?q=figma", headers=AUTH)).json()
    assert found[0]["note_id"] == str(world.kestrel_call.id)
    assert found[0]["para_bucket"] == "project"
    assert any("Figma" in p["text"] for p in found[0]["passages"])
    assert (await c.get("/search?q=nothing+like+this+zzqx", headers=AUTH)).json() == []
    assert (await c.get("/search?q=", headers=AUTH)).status_code == 422
    assert (await c.get("/search?q=figma")).status_code == 401


async def test_note_detail_lists_entities_and_edit_queues_reindex(
    harness: Harness, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    c = harness.client
    detail = (await c.get(f"/notes/{world.kestrel_call.id}", headers=AUTH)).json()
    assert {(e["name"], e["relation"]) for e in detail["entities"]} == {
        ("Kestrel", "about"),
        ("Marta Silva", "mentions"),
    }

    moved = await c.patch(
        f"/notes/{world.kestrel_call.id}", json={"para_bucket": "archive"}, headers=AUTH
    )
    assert moved.json()["para_bucket"] == "archive" and moved.json()["para_locked"] is True
    assert harness.reindexed == []  # moving buckets doesn't change the text

    edited = await c.patch(
        f"/notes/{world.kestrel_call.id}", json={"body": "Figma and Mapbox."}, headers=AUTH
    )
    assert edited.json()["revision"] == 3
    assert harness.reindexed == [world.kestrel_call.id]
    missing = await c.patch(f"/notes/{uuid.uuid4()}", json={"body": "x"}, headers=AUTH)
    assert missing.status_code == 404


async def test_entity_list_and_detail(
    harness: Harness, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    c = harness.client
    people = (await c.get("/entities?type=person", headers=AUTH)).json()
    assert {p["name"] for p in people} == {"Ben Okafor", "Marta Silva"}
    assert [p["name"] for p in (await c.get("/entities?q=marta", headers=AUTH)).json()] == [
        "Marta Silva"
    ]

    atlas_id = next(
        e["id"]
        for e in (await c.get("/entities?type=project", headers=AUTH)).json()
        if e["name"] == "Atlas"
    )
    detail = (await c.get(f"/entities/{atlas_id}", headers=AUTH)).json()
    assert [(f["value"], f["is_current"]) for f in detail["facts"]] == [
        ("2026-09-15", True),
        ("2026-06-30", False),
    ]
    assert detail["links"][0]["direction"] == "in"
    assert detail["links"][0]["entity"]["name"] == "Ben Okafor"
    assert [n["title"] for n in detail["notes"]] == ["Steering", "Atlas overview"]
    assert [(t["kind"], t["title"]) for t in detail["timeline"]] == [
        ("meeting", "Steering"),
        ("note", "Atlas overview"),
    ]
    assert [t["title"] for t in detail["tasks"]] == ["Send fortnightly status"]
    assert world.steering.id  # used

    marta_id = next(p["id"] for p in people if p["name"] == "Marta Silva")
    marta = (await c.get(f"/entities/{marta_id}", headers=AUTH)).json()
    assert marta["commitments"][0]["overdue"] is True  # due May 2026, now is later


async def test_commitments_and_tasks_can_be_completed(
    harness: Harness, session: AsyncSession, user: User, write_deps: WriteDeps
) -> None:
    await build_world(session, user, write_deps)
    c = harness.client
    [commitment] = (await c.get("/commitments", headers=AUTH)).json()
    done = await c.patch(f"/commitments/{commitment['id']}", json={"status": "done"}, headers=AUTH)
    assert done.json()["status"] == "done" and done.json()["overdue"] is False
    assert (await c.get("/commitments", headers=AUTH)).json() == []
    assert len((await c.get("/commitments?status=all", headers=AUTH)).json()) == 1

    [task] = (await c.get("/tasks", headers=AUTH)).json()
    bad = await c.patch(f"/tasks/{task['id']}", json={"status": "nope"}, headers=AUTH)
    assert bad.status_code == 422
    await c.patch(f"/tasks/{task['id']}", json={"status": "done"}, headers=AUTH)
    assert (await c.get("/tasks", headers=AUTH)).json() == []


# --- agent tools -----------------------------------------------------------------------------


async def run_tool(
    session: AsyncSession,
    user: User,
    settings: Settings,
    name: str,
    args: dict[str, Any],
    **kw: Any,
) -> Any:
    ctx = ToolContext(session=session, user_id=user.id, settings=settings, embedder=None, **kw)
    return await ToolRegistry(graph_tools()).execute(name, args, ctx)


async def test_get_entity_cites_the_notes_facts_came_from(
    session: AsyncSession, user: User, settings: Settings, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    out = await run_tool(session, user, settings, "get_entity", {"name": "atlas"})
    sources = [r["source"] for r in out.content]
    assert sources[0].startswith("entity:")
    by_source = {r["source"]: [b["text"] for b in r["content"]] for r in out.content}
    steering_lines = by_source[f"note:{world.steering.id}"]
    assert any("launch_date = 2026-09-15 (current" in line for line in steering_lines)
    overview_lines = by_source[f"note:{world.atlas_overview.id}"]
    assert any("2026-06-30 (no longer true" in line for line in overview_lines)
    assert any("Ben Okafor works on Atlas" in line for line in overview_lines)
    assert all(r["type"] == "search_result" for r in out.content)

    by_alias = await run_tool(session, user, settings, "get_entity", {"name": "Ben"})
    assert "Ben Okafor (person): Tech lead." in by_alias.content[0]["content"][0]["text"]
    missing = await run_tool(session, user, settings, "get_entity", {"name": "Nobody"})
    assert "No person" in missing.content


async def test_list_commitments_and_tasks(
    session: AsyncSession, user: User, settings: Settings, write_deps: WriteDeps
) -> None:
    world = await build_world(session, user, write_deps)
    owed = await run_tool(
        session, user, settings, "list_commitments", {"status": "open", "direction": "i_owe"}
    )
    [result] = owed.content
    assert result["source"] == f"note:{world.kestrel_call.id}"
    assert result["content"][0]["text"].startswith("You promised Marta Silva: Figma access, due")
    assert "(OVERDUE)" in result["content"][0]["text"]
    none = await run_tool(
        session, user, settings, "list_commitments", {"status": "open", "direction": "owed_to_me"}
    )
    assert none.content == "No matching commitments in your notes."

    tasks = await run_tool(session, user, settings, "list_tasks", {"project": "Atlas"})
    assert "To do: Send fortnightly status" in tasks.content[0]["content"][0]["text"]


async def test_create_task_and_save_note(
    session: AsyncSession, user: User, settings: Settings
) -> None:
    queued: list[uuid.UUID] = []

    async def enqueue(item_id: uuid.UUID) -> None:
        queued.append(item_id)

    created = await run_tool(
        session, user, settings, "create_task", {"title": "Call the plumber", "due": "2026-12-23"}
    )
    assert created.content.startswith("Created task: Call the plumber, due Wed 23 Dec 2026")
    tasks = await run_tool(session, user, settings, "list_tasks", {"project": ""})
    assert tasks.content[-1]["source"] == "tasks:chat"

    saved = await run_tool(
        session,
        user,
        settings,
        "save_note",
        {"title": "Wi-Fi", "body": "Password is on the router."},
        enqueue=enqueue,
    )
    assert saved.content.startswith("Saved the note") and len(queued) == 1
