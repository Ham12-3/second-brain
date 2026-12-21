"""The orchestrator: a hand-written tool-use loop over the Messages API (ADR 0001).

Every run is logged: an `agent_runs` row with totals, one `agent_steps` row per model call
and per tool call, and the conversation stored as raw content blocks (append-only, so
thinking blocks replay unchanged).
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from zoneinfo import ZoneInfo

import anthropic
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.agent.model import ChatModel, CitationDelta, ModelTurn, TextDelta, TurnDone, Usage
from brainos.agent.pricing import cost_usd
from brainos.agent.prompts import Prompt, load_prompt
from brainos.config import Settings
from brainos.db.enums import Channel, MessageRole, RunStatus, StepKind
from brainos.db.models import AgentRun, AgentStep, Conversation, ConversationMessage, Note
from brainos.logs import redact
from brainos.memory.embeddings import Embedder
from brainos.tools.base import Tool, ToolContext, ToolOutput, ToolRegistry
from brainos.tools.memory_tools import parse_note_source

log = logging.getLogger(__name__)

EventType = Literal["run", "text", "citation", "tool", "done", "error"]
MAX_LOGGED_STRING = 500


@dataclass(frozen=True)
class AgentEvent:
    type: EventType
    data: dict[str, Any]


@dataclass
class Source:
    """A note cited in the answer. `n` is its 1-based marker number."""

    n: int
    note_id: str
    title: str
    cited_texts: list[str] = field(default_factory=list)


@dataclass
class Answer:
    text: str
    segments: list[dict[str, Any]]  # [{"text": str, "sources": [n, ...]}]
    sources: list[Source]


def build_answer(content: list[dict[str, Any]], titles: dict[str, str]) -> Answer:
    """Turn the final assistant turn into text segments with numbered note sources."""
    sources: dict[str, Source] = {}
    segments: list[dict[str, Any]] = []
    for block in content:
        if block.get("type") != "text":
            continue
        markers: list[int] = []
        for citation in block.get("citations") or []:
            note_id = parse_note_source(str(citation.get("source", "")))
            if citation.get("type") != "search_result_location" or note_id is None:
                continue
            key = str(note_id)
            if key not in sources:
                sources[key] = Source(
                    n=len(sources) + 1,
                    note_id=key,
                    title=titles.get(key) or str(citation.get("title") or "Untitled"),
                )
            cited = str(citation.get("cited_text", "")).strip()
            if cited and cited not in sources[key].cited_texts:
                sources[key].cited_texts.append(cited)
            if sources[key].n not in markers:
                markers.append(sources[key].n)
        segments.append({"text": block.get("text", ""), "sources": markers})
    text = "".join(s["text"] for s in segments).strip()
    return Answer(text=text, segments=segments, sources=list(sources.values()))


GENERIC_ERROR = "The assistant hit an error. Please try again."


def user_facing_error(exc: BaseException) -> str:
    """A safe, actionable message for the person chatting. Details stay in the run log."""
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return "The model API rejected the credentials. Check ANTHROPIC_API_KEY in .env."
    if "Could not resolve authentication" in str(exc):
        return "No model credentials are set. Add ANTHROPIC_API_KEY to .env and restart the API."
    if isinstance(exc, anthropic.RateLimitError):
        return "The model API is rate limiting requests. Try again in a minute."
    if isinstance(exc, anthropic.APIConnectionError):
        return "Couldn't reach the model API. Check the network and try again."
    if isinstance(exc, anthropic.NotFoundError):
        return "The model API doesn't recognise AGENT_MODEL. Check the model name in .env."
    return GENERIC_ERROR


def _redact_json(value: Any) -> Any:
    """Redact secrets and truncate long strings before storing tool inputs in the run log."""
    if isinstance(value, str):
        value = redact(value)
        return value if len(value) <= MAX_LOGGED_STRING else value[:MAX_LOGGED_STRING] + "…"
    if isinstance(value, dict):
        return {k: _redact_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_redact_json(v) for v in value]
    return value


def user_turn_text(question: str, now: datetime, tz: str) -> str:
    # The date lives in the user turn, never the system prompt, so the cached prefix
    # (tools + system) stays byte-identical across days.
    local = now.astimezone(ZoneInfo(tz))
    return f"<current_date>{local:%A %d %B %Y, %H:%M} ({tz})</current_date>\n\n{question}"


class Orchestrator:
    def __init__(
        self,
        *,
        model: ChatModel,
        registry: ToolRegistry,
        settings: Settings,
        embedder: Embedder | None,
        prompt: Prompt | None = None,
        enqueue: Callable[[uuid.UUID], Awaitable[None]] | None = None,
        external_tools: Callable[[], Awaitable[list[Tool]]] | None = None,
        agent_name: str = "orchestrator",
    ) -> None:
        self.agent_name = agent_name
        self.enqueue = enqueue
        self.external_tools = external_tools
        self.model = model
        self.registry = registry
        self.settings = settings
        self.embedder = embedder
        self.prompt = prompt or load_prompt("orchestrator")

    def system_blocks(self) -> list[dict[str, Any]]:
        return [{"type": "text", "text": self.prompt.text, "cache_control": {"type": "ephemeral"}}]

    async def _conversation(
        self,
        session: AsyncSession,
        user_id: uuid.UUID,
        conversation_id: uuid.UUID | None,
        channel: Channel,
        title: str,
    ) -> Conversation:
        if conversation_id is not None:
            conversation = await session.scalar(
                select(Conversation).where(
                    Conversation.id == conversation_id, Conversation.user_id == user_id
                )
            )
            if conversation is None:
                raise LookupError("conversation not found")
            return conversation
        conversation = Conversation(user_id=user_id, channel=channel, title=title[:120])
        session.add(conversation)
        await session.flush()
        return conversation

    async def _history(
        self, session: AsyncSession, conversation_id: uuid.UUID
    ) -> list[dict[str, Any]]:
        rows = await session.scalars(
            select(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
            .order_by(ConversationMessage.ordinal)
        )
        return [{"role": r.role.value, "content": r.content} for r in rows]

    async def run(
        self,
        session: AsyncSession,
        *,
        user_id: uuid.UUID,
        question: str,
        conversation_id: uuid.UUID | None = None,
        channel: Channel = Channel.WEB,
        now: datetime | None = None,
        title: str | None = None,
        context: list[dict[str, Any]] | None = None,
    ) -> AsyncIterator[AgentEvent]:
        """`context`: extra user-turn blocks (e.g. citable search results gathered in code)."""
        now = now or datetime.now(UTC)
        started = time.monotonic()
        conversation = await self._conversation(
            session, user_id, conversation_id, channel, title or question
        )
        messages = await self._history(session, conversation.id)
        next_ordinal = len(messages)

        run = AgentRun(
            user_id=user_id,
            agent=self.agent_name,
            conversation_id=conversation.id,
            channel=channel,
            model=self.model.name,
            prompt_version=self.prompt.id,
            input=redact(question)[:4000],
        )
        session.add(run)
        await session.flush()
        run_id = run.id  # kept as a plain value: the error path can't touch a broken session

        async def persist(role: MessageRole, content: list[dict[str, Any]]) -> None:
            nonlocal next_ordinal
            session.add(
                ConversationMessage(
                    user_id=user_id,
                    conversation_id=conversation.id,
                    ordinal=next_ordinal,
                    role=role,
                    content=content,
                    run_id=run.id,
                )
            )
            next_ordinal += 1
            await session.flush()

        step_no = 0
        totals = Usage()
        total_cost = Decimal(0)

        async def log_step(**fields: Any) -> None:
            nonlocal step_no
            session.add(AgentStep(user_id=user_id, run_id=run.id, ordinal=step_no, **fields))
            step_no += 1
            await session.flush()

        user_content: list[dict[str, Any]] = [
            {"type": "text", "text": user_turn_text(question, now, self.settings.timezone)},
            *(context or []),
        ]
        messages.append({"role": "user", "content": user_content})
        await persist(MessageRole.USER, user_content)
        await session.commit()
        yield AgentEvent("run", {"run_id": str(run.id), "conversation_id": str(conversation.id)})

        ctx = ToolContext(
            session=session,
            user_id=user_id,
            settings=self.settings,
            embedder=self.embedder,
            run_id=run.id,
            enqueue=self.enqueue,
        )
        final: ModelTurn | None = None
        registry = self.registry
        if self.external_tools is not None:
            try:
                registry = registry.with_tools(await self.external_tools())
            except Exception:
                log.warning("external tools unavailable for run %s", run.id, exc_info=True)
        try:
            for _ in range(self.settings.agent_max_iterations):
                t0 = time.monotonic()
                turn: ModelTurn | None = None
                async for event in self.model.stream(
                    system=self.system_blocks(),
                    tools=registry.definitions(),
                    messages=messages,
                    max_tokens=self.settings.agent_max_tokens,
                ):
                    if isinstance(event, TextDelta):
                        yield AgentEvent("text", {"text": event.text})
                    elif isinstance(event, CitationDelta):
                        yield AgentEvent("citation", event.citation)
                    elif isinstance(event, TurnDone):
                        turn = event.turn
                if turn is None:
                    raise RuntimeError("model stream ended without a final message")

                cost = cost_usd(turn.model, turn.usage)
                totals += turn.usage
                total_cost += cost or 0
                await log_step(
                    kind=StepKind.MODEL_CALL,
                    name=turn.model,
                    input={"messages": len(messages)},
                    output={
                        "stop_reason": turn.stop_reason,
                        "blocks": [b.get("type") for b in turn.content],
                        "priced": cost is not None,
                        **({"stop_details": turn.stop_details} if turn.stop_details else {}),
                    },
                    input_tokens=turn.usage.input_tokens,
                    output_tokens=turn.usage.output_tokens,
                    cache_read_tokens=turn.usage.cache_read_tokens,
                    cache_write_tokens=turn.usage.cache_write_tokens,
                    cost_usd=cost or 0,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
                messages.append({"role": "assistant", "content": turn.content})
                await persist(MessageRole.ASSISTANT, turn.content)
                final = turn

                if turn.stop_reason == "pause_turn":
                    continue
                tool_uses = [b for b in turn.content if b.get("type") == "tool_use"]
                if turn.stop_reason != "tool_use" or not tool_uses:
                    break

                results: list[dict[str, Any]] = []
                for block in tool_uses:
                    name, args = block["name"], dict(block.get("input") or {})
                    yield AgentEvent("tool", {"name": name, "status": "started"})
                    t1 = time.monotonic()
                    output: ToolOutput = await registry.execute(name, args, ctx)
                    await log_step(
                        kind=StepKind.TOOL_CALL,
                        name=name,
                        input=_redact_json(args),
                        # Raw external results stay out of the log (the model saw them).
                        output={
                            "summary": output.summary,
                            **{k: v for k, v in (output.data or {}).items() if k != "raw"},
                        },
                        error=output.summary if output.is_error else None,
                        latency_ms=int((time.monotonic() - t1) * 1000),
                    )
                    yield AgentEvent(
                        "tool",
                        {
                            "name": name,
                            "status": "error" if output.is_error else "done",
                            "summary": output.summary,
                        },
                    )
                    result: dict[str, Any] = {
                        "type": "tool_result",
                        "tool_use_id": block["id"],
                        "content": output.content,
                    }
                    if output.is_error:
                        result["is_error"] = True
                    results.append(result)
                # All results go back in one user message (keeps parallel tool use working).
                messages.append({"role": "user", "content": results})
                await persist(MessageRole.USER, results)
                await session.commit()

            answer = await self._answer(session, final)
            run.status = RunStatus.SUCCEEDED
            run.output = answer.text[:20000]
            self._finish(run, totals, total_cost, started)
            await session.commit()
            yield AgentEvent(
                "done",
                {
                    "run_id": str(run.id),
                    "conversation_id": str(conversation.id),
                    "answer": answer.text,
                    "segments": answer.segments,
                    "sources": [s.__dict__ for s in answer.sources],
                    "stop_reason": final.stop_reason if final else None,
                    "usage": totals.__dict__,
                    "cost_usd": str(total_cost),
                },
            )
        except Exception as exc:
            await session.rollback()
            log.exception("agent run %s failed", run_id)
            try:
                failed = await session.get(AgentRun, run_id)
                if failed is not None:
                    failed.status = RunStatus.FAILED
                    failed.error = redact(f"{type(exc).__name__}: {exc}")[:2000]
                    self._finish(failed, totals, total_cost, started)
                    await session.commit()
            except Exception:
                log.exception("could not record failure of run %s", run_id)
            yield AgentEvent(
                "error",
                {"run_id": str(run_id), "message": user_facing_error(exc)},
            )

    def _finish(self, run: AgentRun, totals: Usage, cost: Decimal, started: float) -> None:
        run.input_tokens = totals.input_tokens
        run.output_tokens = totals.output_tokens
        run.cache_read_tokens = totals.cache_read_tokens
        run.cache_write_tokens = totals.cache_write_tokens
        run.cost_usd = cost
        run.latency_ms = int((time.monotonic() - started) * 1000)
        run.finished_at = datetime.now(UTC)

    async def _answer(self, session: AsyncSession, final: ModelTurn | None) -> Answer:
        if final is None:
            return Answer("", [], [])
        note_ids = {
            str(nid)
            for b in final.content
            for c in (b.get("citations") or [])
            if (nid := parse_note_source(str(c.get("source", "")))) is not None
        }
        titles: dict[str, str] = {}
        if note_ids:
            rows = await session.execute(
                select(Note.id, Note.title).where(Note.id.in_([uuid.UUID(n) for n in note_ids]))
            )
            titles = {str(i): t for i, t in rows}
        answer = build_answer(final.content, titles)
        if final.stop_reason == "refusal" and not answer.text:
            answer.text = "I can't help with that request."
            answer.segments = [{"text": answer.text, "sources": []}]
        elif final.stop_reason == "max_tokens":
            answer.text += "\n\n(Answer cut short: it hit the length limit.)"
            answer.segments.append(
                {"text": "\n\n(Answer cut short: it hit the length limit.)", "sources": []}
            )
        elif final.stop_reason == "tool_use":
            note = "\n\n(Stopped after the maximum number of steps.)"
            answer.text += note
            answer.segments.append({"text": note, "sources": []})
        return answer


async def conversation_length(session: AsyncSession, conversation_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(ConversationMessage)
            .where(ConversationMessage.conversation_id == conversation_id)
        )
        or 0
    )


def dumps(event: AgentEvent) -> str:
    return json.dumps(event.data, default=str)
