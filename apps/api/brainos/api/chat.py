"""Chat, streamed over Server-Sent Events."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Callable

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from brainos.agent.orchestrator import AgentEvent, Orchestrator
from brainos.api.auth import CurrentUser
from brainos.db.enums import Channel

router = APIRouter(tags=["chat"])

OrchestratorFactory = Callable[[], Orchestrator]


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    conversation_id: uuid.UUID | None = None


def sse(event: AgentEvent) -> str:
    return f"event: {event.type}\ndata: {json.dumps(event.data, default=str)}\n\n"


@router.post("/chat")
async def chat(body: ChatRequest, request: Request, user: CurrentUser) -> StreamingResponse:
    factory: OrchestratorFactory = request.app.state.orchestrator_factory
    try:
        orchestrator = factory()
        orchestrator.enqueue = request.app.state.enqueue  # save_note queues its item
        orchestrator.external_tools = request.app.state.tool_source.tools  # MCP tools
    except RuntimeError as exc:  # e.g. AGENT_MODEL or an API key missing
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    sessionmaker = request.app.state.db.sessionmaker

    async def stream() -> AsyncIterator[str]:
        # The session lives inside the generator: it must outlive the request handler.
        async with sessionmaker() as session:
            try:
                async for event in orchestrator.run(
                    session,
                    user_id=user.id,
                    question=body.message,
                    conversation_id=body.conversation_id,
                    channel=Channel.WEB,
                ):
                    yield sse(event)
            except LookupError:
                yield sse(AgentEvent("error", {"message": "Conversation not found."}))

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
