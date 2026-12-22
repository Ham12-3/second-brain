from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from brainos.agent.orchestrator import Orchestrator
from brainos.api.app import create_app
from brainos.api.auth import LoginThrottle, issue_token, verify_token
from brainos.config import Settings
from brainos.db.enums import SourceKind
from brainos.db.models import User
from brainos.memory.write import WriteDeps, capture_text, process_item
from brainos.security import hash_password
from brainos.tools.base import ToolRegistry
from brainos.tools.memory_tools import memory_tools
from tests.fakes import FakeChatModel, answer_citing_first_result, plain_answer, tool_call

PASSWORD = "correct horse battery"


@dataclass
class SharedDb:
    """Stands in for brainos.db.session.Database, bound to the test's rolled-back connection."""

    sessionmaker: async_sessionmaker[AsyncSession]
    engine: AsyncEngine

    async def dispose(self) -> None:
        return None


@pytest.fixture
def auth_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "web_password_hash": SecretStr(hash_password(PASSWORD)),
            "session_secret": SecretStr("test-session-secret-0123456789"),
        }
    )


@pytest.fixture
async def client_for(
    sessionmaker: async_sessionmaker[AsyncSession], engine: AsyncEngine
) -> AsyncIterator[Any]:
    clients: list[AsyncClient] = []
    contexts: list[Any] = []

    async def make(settings: Settings, model: FakeChatModel | None = None) -> AsyncClient:
        def factory() -> Orchestrator:
            from brainos.memory.embeddings import FakeEmbedder

            return Orchestrator(
                model=model or FakeChatModel([]),
                registry=ToolRegistry(memory_tools()),
                settings=settings,
                embedder=FakeEmbedder(settings.embedding_dimensions),
            )

        async def no_queue(item_id: object) -> None:
            return None

        app = create_app(
            settings,
            database=SharedDb(sessionmaker, engine),  # type: ignore[arg-type]
            orchestrator_factory=factory,
            enqueue=no_queue,  # type: ignore[arg-type]
        )
        ctx = app.router.lifespan_context(app)
        await ctx.__aenter__()
        contexts.append(ctx)
        client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
        clients.append(client)
        return client

    yield make
    for client in clients:
        await client.aclose()
    for ctx in contexts:
        await ctx.__aexit__(None, None, None)


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines())
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def login(client: AsyncClient) -> dict[str, str]:
    resp = await client.post("/auth/login", json={"password": PASSWORD})
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


async def test_login_requires_configuration(client_for: Any, settings: Settings) -> None:
    client = await client_for(settings)
    resp = await client.post("/auth/login", json={"password": "x"})
    assert resp.status_code == 503


async def test_login_rejects_wrong_password(
    client_for: Any, auth_settings: Settings, user: User
) -> None:
    client = await client_for(auth_settings)
    assert (await client.post("/auth/login", json={"password": "nope"})).status_code == 401
    assert (await client.post("/auth/login", json={"password": PASSWORD})).status_code == 200


async def test_repeated_wrong_passwords_are_throttled(
    client_for: Any, auth_settings: Settings, user: User
) -> None:
    client = await client_for(auth_settings.model_copy(update={"login_max_failures": 3}))
    for _ in range(3):
        assert (await client.post("/auth/login", json={"password": "nope"})).status_code == 401
    # Even the right password waits: the attacker mustn't learn when they've guessed it.
    resp = await client.post("/auth/login", json={"password": PASSWORD})
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) > 0
    assert "Try again in 15 min" in resp.json()["detail"]


def test_login_throttle_window_slides() -> None:
    now = [0.0]
    throttle = LoginThrottle(max_failures=2, window_seconds=60, clock=lambda: now[0])
    throttle.failed()
    now[0] = 30
    throttle.failed()
    assert throttle.retry_after() == 30
    now[0] = 60  # the first failure has aged out
    assert throttle.retry_after() is None
    throttle.failed()
    assert throttle.retry_after() == 30


def test_tokens_expire_and_resist_tampering(auth_settings: Settings) -> None:
    user_id = uuid.uuid4()
    token = issue_token(auth_settings, user_id, now=1000).token
    assert verify_token(auth_settings, token, now=1001) == user_id
    assert verify_token(auth_settings, token, now=1000 + 15 * 24 * 3600) is None
    forged = f"{uuid.uuid4()}.{token.split('.', 1)[1]}"
    assert verify_token(auth_settings, forged, now=1001) is None
    other = auth_settings.model_copy(update={"session_secret": SecretStr("another-secret-xyz")})
    assert verify_token(other, token, now=1001) is None
    assert verify_token(auth_settings, "garbage", now=1001) is None


async def test_chat_needs_auth(client_for: Any, auth_settings: Settings) -> None:
    client = await client_for(auth_settings)
    assert (await client.post("/chat", json={"message": "hi"})).status_code == 401
    bad = {"Authorization": "Bearer nonsense"}
    assert (await client.post("/chat", json={"message": "hi"}, headers=bad)).status_code == 401


async def test_chat_streams_cited_answer(
    client_for: Any,
    auth_settings: Settings,
    user: User,
    session: AsyncSession,
    write_deps: WriteDeps,
) -> None:
    item, _ = await capture_text(
        session,
        user_id=user.id,
        kind=SourceKind.VAULT_IMPORT,
        text="# Atlas\n\nWe chose Postgres.",
        external_ref="atlas.md",
    )
    note = await process_item(session, item.id, write_deps)
    await session.commit()

    model = FakeChatModel(
        [tool_call("search_memory", {"query": "database"}), answer_citing_first_result()]
    )
    client = await client_for(auth_settings, model)
    headers = await login(client)

    resp = await client.post("/chat", json={"message": "Which DB?"}, headers=headers)
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(resp.text)
    assert events[0][0] == "run"
    kind, done = events[-1]
    assert kind == "done"
    assert done["answer"] == "You chose Postgres."
    assert done["sources"][0]["note_id"] == str(note.id)

    note_resp = await client.get(f"/notes/{note.id}", headers=headers)
    assert note_resp.status_code == 200
    assert note_resp.json()["title"] == "Atlas"


async def test_chat_continues_a_conversation_and_rejects_unknown_ones(
    client_for: Any, auth_settings: Settings, user: User
) -> None:
    model = FakeChatModel([plain_answer("One."), plain_answer("Two.")])
    client = await client_for(auth_settings, model)
    headers = await login(client)
    first = parse_sse((await client.post("/chat", json={"message": "a"}, headers=headers)).text)
    conversation_id = first[-1][1]["conversation_id"]
    second = parse_sse(
        (
            await client.post(
                "/chat", json={"message": "b", "conversation_id": conversation_id}, headers=headers
            )
        ).text
    )
    assert second[-1][1]["answer"] == "Two."
    assert len(model.calls[1]["messages"]) == 3

    unknown = parse_sse(
        (
            await client.post(
                "/chat",
                json={"message": "c", "conversation_id": str(uuid.uuid4())},
                headers=headers,
            )
        ).text
    )
    assert unknown == [("error", {"message": "Conversation not found."})]


async def test_notes_are_private_to_their_owner(
    client_for: Any,
    auth_settings: Settings,
    user: User,
    session: AsyncSession,
    write_deps: WriteDeps,
) -> None:
    # Created later than the owner, so login resolves to `user`.
    other = User(email="someone@example.com", created_at=datetime(2100, 1, 1, tzinfo=UTC))
    session.add(other)
    await session.flush()
    item, _ = await capture_text(
        session, user_id=other.id, kind=SourceKind.MANUAL, text="# Secret\n\nx", external_ref="s.md"
    )
    note = await process_item(session, item.id, write_deps)
    await session.commit()

    client = await client_for(auth_settings)
    headers = await login(client)  # logs in as the owner (first user)
    assert (await client.get(f"/notes/{note.id}", headers=headers)).status_code == 404
