"""HTTP client for the BrainOS API. The MCP server holds no data and no model keys."""

from __future__ import annotations

from typing import Any

import httpx


class ApiError(Exception):
    """A failure worth telling the model about. The message is safe to show."""


class BrainOSClient:
    def __init__(
        self, base_url: str, token: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(30.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable. Is the API running?") from exc
        if response.status_code == 404:
            raise ApiError("Not found.")
        if response.status_code == 401:
            raise ApiError("BrainOS rejected the service token (check SERVICE_TOKEN).")
        if response.status_code >= 400:
            try:
                detail = response.json().get("detail")
            except ValueError:
                detail = None
            raise ApiError(f"BrainOS error {response.status_code}: {detail or response.text[:200]}")
        return response.json()

    async def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = await self._request(
            "GET", "/search", params={"q": query, "limit": limit}
        )
        return result

    async def note(self, note_id: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._request("GET", f"/notes/{note_id}")
        return result

    async def capture(self, text: str) -> dict[str, Any]:
        result: dict[str, Any] = await self._request(
            "POST", "/capture/text", json={"text": text, "kind": "mcp"}
        )
        return result
