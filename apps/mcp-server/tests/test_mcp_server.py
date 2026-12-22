"""The BrainOS MCP server, driven by a real MCP client in-process; the API is mocked."""

from __future__ import annotations

import json
from typing import Any

import httpx
from brainos_mcp.client import BrainOSClient
from brainos_mcp.server import build_server
from mcp import Client

NOTE_ID = "6f1c9a52-6a1e-4d43-9d0c-6f6f1f4f3a11"
TOKEN = "mcp-service-token"


def api(handler: Any) -> BrainOSClient:
    return BrainOSClient("http://api.test", TOKEN, transport=httpx.MockTransport(handler))


def text_of(result: Any) -> str:
    return "\n".join(block.text for block in result.content)


async def test_tools_are_listed_with_read_only_hints() -> None:
    server = build_server(api(lambda r: httpx.Response(500)), None)
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
    assert set(tools) == {"search_memory", "get_note", "save_note"}
    assert tools["search_memory"].annotations.read_only_hint is True
    assert tools["get_note"].annotations.read_only_hint is True
    assert tools["save_note"].annotations.read_only_hint is False
    assert tools["save_note"].annotations.destructive_hint is False


async def test_search_formats_passages_with_note_ids_and_links() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "note_id": NOTE_ID,
                    "title": "Kestrel call with Marta",
                    "date": "2026-05-02T10:00:00Z",
                    "para_bucket": "project",
                    "passages": [{"context": "Kestrel call > Decisions", "text": "Mapbox."}],
                }
            ],
        )

    server = build_server(api(handler), "https://brain.test")
    async with Client(server) as client:
        result = await client.call_tool("search_memory", {"query": "map provider", "limit": 3})
    out = text_of(result)
    assert "[1] Kestrel call with Marta (2026-05-02, project)" in out
    assert f"note_id: {NOTE_ID}" in out and f"https://brain.test/notes/{NOTE_ID}" in out
    assert "- [Kestrel call > Decisions] Mapbox." in out
    assert seen[0].url.path == "/search"
    assert dict(seen[0].url.params) == {"q": "map provider", "limit": "3"}
    assert seen[0].headers["authorization"] == f"Bearer {TOKEN}"


async def test_search_with_no_results_and_with_the_api_down() -> None:
    empty = build_server(api(lambda r: httpx.Response(200, json=[])), None)
    async with Client(empty) as client:
        assert text_of(await client.call_tool("search_memory", {"query": "x"})) == (
            "No matching notes in BrainOS."
        )

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    async with Client(build_server(api(down), None)) as client:
        out = text_of(await client.call_tool("search_memory", {"query": "x"}))
    assert "unreachable" in out


async def test_get_note_reads_the_note_and_rejects_bad_ids() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == f"/notes/{NOTE_ID}":
            return httpx.Response(
                200,
                json={
                    "id": NOTE_ID,
                    "title": "Kestrel call",
                    "body": "We chose Mapbox.",
                    "para_bucket": "project",
                    "para_ref": "Kestrel",
                    "occurred_at": "2026-05-02T10:00:00Z",
                    "updated_at": "2026-12-21T10:00:00Z",
                    "entities": [{"name": "Marta Silva", "type": "person"}],
                },
            )
        return httpx.Response(404, json={"detail": "note not found"})

    async with Client(build_server(api(handler), None)) as client:
        out = text_of(await client.call_tool("get_note", {"note_id": NOTE_ID}))
        bad = text_of(await client.call_tool("get_note", {"note_id": "kestrel"}))
        missing = text_of(
            await client.call_tool("get_note", {"note_id": "00000000-0000-0000-0000-000000000000"})
        )
    assert out.startswith("# Kestrel call")
    assert "filed under: project / Kestrel" in out and "mentions: Marta Silva (person)" in out
    assert out.endswith("We chose Mapbox.")
    assert "isn't a note_id" in bad
    assert "Not found" in missing


async def test_save_note_captures_as_mcp_and_reports_duplicates() -> None:
    bodies: list[dict[str, Any]] = []
    created = iter([True, False])

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            201,
            json={
                "item_id": "item-1",
                "status": "inbox",
                "content_type": "text/markdown",
                "created": next(created),
            },
        )

    async with Client(build_server(api(handler), None)) as client:
        args = {"title": "Map provider decision", "body": "We chose Mapbox over Google Maps."}
        first = text_of(await client.call_tool("save_note", args))
        again = text_of(await client.call_tool("save_note", args))
    assert bodies[0] == {
        "text": "# Map provider decision\n\nWe chose Mapbox over Google Maps.\n",
        "kind": "mcp",
    }
    assert "Saved to the BrainOS inbox (item item-1)" in first
    assert "Already in BrainOS" in again
