"""Tools, risk levels and the registry that enforces them.

Risk levels:
- read: runs freely.
- write_internal: runs freely; logged as an agent step like every tool call.
- external: changes something outside BrainOS. Never runs inside the agent loop. The
  registry records an approval request and tells the model it is waiting; an executor runs
  it only after the user approves (Phase 4). This is what stops instructions hidden in
  saved content from making BrainOS act.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from brainos.config import Settings
from brainos.db.enums import RiskLevel
from brainos.db.models import Approval
from brainos.memory.embeddings import Embedder

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolContext:
    session: AsyncSession
    user_id: uuid.UUID
    settings: Settings
    embedder: Embedder | None
    run_id: uuid.UUID | None = None
    # Queue a captured item for processing (None: it waits in the inbox for the worker).
    enqueue: Callable[[uuid.UUID], Awaitable[None]] | None = None


@dataclass(frozen=True)
class ToolOutput:
    """`content` goes back to the model as the tool_result content."""

    content: str | list[dict[str, Any]]
    is_error: bool = False
    summary: str = ""  # short, for the run log
    data: dict[str, Any] | None = None  # structured extras for the log (no secrets)


Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[ToolOutput]]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    risk: RiskLevel
    handler: Handler
    preview: Callable[[dict[str, Any]], str] | None = None  # required for external tools
    strict: bool = True  # the API guarantees the input matches the schema

    def definition(self) -> dict[str, Any]:
        definition: dict[str, Any] = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }
        if self.strict:
            definition["strict"] = True
        return definition


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.risk is RiskLevel.EXTERNAL and tool.preview is None:
                raise ValueError(f"external tool {tool.name} needs a preview for approvals")
            if tool.name in self._tools:
                raise ValueError(f"duplicate tool {tool.name}")
            self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def with_tools(self, extra: list[Tool]) -> ToolRegistry:
        """A registry with these extra tools added (e.g. external MCP tools for one run)."""
        return ToolRegistry([*self._tools.values(), *extra])

    def definitions(self) -> list[dict[str, Any]]:
        # Sorted, so the tool block is byte-identical across requests (prompt caching).
        return [self._tools[name].definition() for name in sorted(self._tools)]

    async def execute(self, name: str, args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
        tool = self._tools.get(name)
        if tool is None:
            return ToolOutput(f"Unknown tool: {name}", is_error=True, summary="unknown tool")

        # Each call runs in a savepoint: a tool that hits a database error rolls back only its
        # own work instead of leaving the whole agent run's transaction unusable.
        try:
            async with ctx.session.begin_nested():
                if tool.risk is RiskLevel.EXTERNAL:
                    return await self._request_approval(tool, args, ctx)
                return await tool.handler(ctx, args)
        except Exception as exc:
            log.exception("tool %s failed", name)
            return ToolOutput(
                f"The tool failed ({type(exc).__name__}). Try a different approach.",
                is_error=True,
                summary=f"error: {type(exc).__name__}",
            )

    async def _request_approval(
        self, tool: Tool, args: dict[str, Any], ctx: ToolContext
    ) -> ToolOutput:
        assert tool.preview is not None
        approval = Approval(
            user_id=ctx.user_id,
            run_id=ctx.run_id,
            tool_name=tool.name,
            risk_level=tool.risk,
            arguments=args,
            preview=tool.preview(args),
            expires_at=datetime.now(UTC) + timedelta(days=ctx.settings.approval_ttl_days),
        )
        ctx.session.add(approval)
        await ctx.session.flush()
        return ToolOutput(
            f"Not done. This action needs the user's approval and has been queued as "
            f"approval {approval.id}. Tell the user it is waiting for their approval; do not "
            f"say it has happened.",
            summary="approval requested",
            data={"approval_id": str(approval.id)},
        )
