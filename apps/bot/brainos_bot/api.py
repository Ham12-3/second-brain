"""HTTP client for the BrainOS API. The bot holds no data and no model keys of its own."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

URL_TYPE = "text/uri-list"
PDF_TYPE = "application/pdf"


class ApiError(Exception):
    """A failure worth telling the user about. The message is safe to show."""


@dataclass(frozen=True)
class Captured:
    item_id: str
    content_type: str
    created: bool


@dataclass(frozen=True)
class Source:
    n: int
    note_id: str
    title: str


@dataclass
class Answer:
    text: str
    conversation_id: str | None
    sources: list[Source] = field(default_factory=list)


class BrainOSClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 120.0,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _post(self, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = await self._http.post(path, **kwargs)
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable right now. Try again shortly.") from exc
        if response.status_code >= 400:
            raise ApiError(_detail(response))
        data: dict[str, Any] = response.json()
        return data

    async def capture_text(self, text: str, external_ref: str | None = None) -> Captured:
        data = await self._post(
            "/capture/text", json={"text": text, "kind": "telegram", "external_ref": external_ref}
        )
        return Captured(data["item_id"], data["content_type"], data["created"])

    async def capture_file(self, data: bytes, filename: str) -> Captured:
        result = await self._post(
            "/capture/file",
            params={"filename": filename, "kind": "telegram"},
            content=data,
            headers={"Content-Type": "application/octet-stream"},
        )
        return Captured(result["item_id"], result["content_type"], result["created"])

    async def pending_approvals(self) -> list[dict[str, Any]]:
        try:
            response = await self._http.get("/approvals", params={"status": "pending"})
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable right now.") from exc
        if response.status_code >= 400:
            raise ApiError(_detail(response))
        data: list[dict[str, Any]] = response.json()
        return data

    async def undelivered_briefs(self) -> list[dict[str, Any]]:
        try:
            response = await self._http.get("/briefs", params={"undelivered": "true"})
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable right now.") from exc
        if response.status_code >= 400:
            raise ApiError(_detail(response))
        data: list[dict[str, Any]] = response.json()
        return data

    async def mark_brief_delivered(self, brief_id: str) -> None:
        try:
            response = await self._http.post(f"/briefs/{brief_id}/delivered")
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable right now.") from exc
        if response.status_code >= 400:
            raise ApiError(_detail(response))

    async def mark_notified(self, approval_id: str) -> None:
        await self._post(f"/approvals/{approval_id}/notified")

    async def decide(self, approval_id: str, approve: bool) -> dict[str, Any]:
        action = "approve" if approve else "reject"
        return await self._post(f"/approvals/{approval_id}/{action}", json={"via": "telegram"})

    async def ask(self, question: str, conversation_id: str | None = None) -> Answer:
        payload = {"message": question, "conversation_id": conversation_id}
        try:
            async with self._http.stream("POST", "/chat", json=payload) as response:
                if response.status_code >= 400:
                    await response.aread()
                    raise ApiError(_detail(response))
                event = "message"
                async for line in response.aiter_lines():
                    if line.startswith("event:"):
                        event = line.removeprefix("event:").strip()
                    elif line.startswith("data:"):
                        data = json.loads(line.removeprefix("data:").strip())
                        if event == "done":
                            return Answer(
                                text=data["answer"],
                                conversation_id=data.get("conversation_id"),
                                sources=[
                                    Source(s["n"], s["note_id"], s["title"])
                                    for s in data.get("sources", [])
                                ],
                            )
                        if event == "error":
                            raise ApiError(data.get("message") or "The assistant hit an error.")
        except httpx.TransportError as exc:
            raise ApiError("BrainOS is unreachable right now. Try again shortly.") from exc
        raise ApiError("The answer stream ended early. Please try again.")


def _detail(response: httpx.Response) -> str:
    try:
        detail = response.json().get("detail")
    except ValueError:
        detail = None
    if isinstance(detail, str):
        return detail
    if response.status_code == 401:
        return "The bot isn't authorised with BrainOS (check SERVICE_TOKEN)."
    return f"BrainOS returned an error ({response.status_code})."
