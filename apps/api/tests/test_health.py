from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from brainos import __version__
from brainos.api.app import create_app
from brainos.config import Settings
from brainos.db.session import Database


async def test_health_reports_app_and_database(settings: Settings) -> None:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {
        "status": "ok",
        "app": "BrainOS",
        "version": __version__,
        "database": "ok",
    }


async def test_health_degrades_when_database_is_down(settings: Settings) -> None:
    dead = Database("postgresql+psycopg://nobody:nopass@127.0.0.1:1/none")
    app = create_app(settings, database=dead)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        resp = await client.get("/health")
    await dead.dispose()
    assert resp.json()["status"] == "degraded"
    assert resp.json()["database"] == "unavailable"
