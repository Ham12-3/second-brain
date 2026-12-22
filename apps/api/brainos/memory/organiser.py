"""The organiser: classify a note into PARA and extract its slice of the knowledge graph.

One structured-output call per note (ORGANISER_MODEL, default FAST_MODEL). The result is
plain data; `memory/graph.py` applies it (entity resolution, fact conflicts, tasks...).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from anthropic import AsyncAnthropic

from brainos.agent import usage_meter
from brainos.agent.prompts import load_prompt

MAX_NOTE_CHARS = 30_000

_STR = {"type": "string"}
_STRS = {"type": "array", "items": _STR}


def _obj(**props: Any) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


SCHEMA: dict[str, Any] = _obj(
    para=_obj(
        bucket={"type": "string", "enum": ["project", "area", "resource", "archive"]}, ref=_STR
    ),
    entities={
        "type": "array",
        "items": _obj(
            name=_STR,
            type={
                "type": "string",
                "enum": ["person", "project", "organisation", "topic", "area", "place"],
            },
            aliases=_STRS,
            description=_STR,
            relation={"type": "string", "enum": ["about", "mentions"]},
        ),
    },
    facts={
        "type": "array",
        "items": _obj(subject=_STR, predicate=_STR, value=_STR, valid_from=_STR),
    },
    links={"type": "array", "items": _obj(subject=_STR, relation=_STR, object=_STR)},
    tasks={"type": "array", "items": _obj(title=_STR, due=_STR)},
    commitments={
        "type": "array",
        "items": _obj(
            direction={"type": "string", "enum": ["i_owe", "owed_to_me"]},
            counterparty=_STR,
            description=_STR,
            due=_STR,
        ),
    },
    episodes={
        "type": "array",
        "items": _obj(
            kind={"type": "string", "enum": ["meeting", "decision", "conversation", "event"]},
            title=_STR,
            date=_STR,
            participants=_STRS,
        ),
    },
)


@dataclass(frozen=True)
class KnownEntity:
    name: str
    type: str
    aliases: list[str]
    facts: list[tuple[str, str]]  # (predicate, value) currently true


@dataclass(frozen=True)
class NoteInput:
    title: str
    body: str
    date: date | None
    known_entities: list[KnownEntity] = field(default_factory=list)
    para_refs: list[str] = field(default_factory=list)


@dataclass
class Organised:
    """The organiser's output, as parsed (validated against SCHEMA by the API)."""

    para_bucket: str
    para_ref: str
    entities: list[dict[str, Any]]
    facts: list[dict[str, str]]
    links: list[dict[str, str]]
    tasks: list[dict[str, str]]
    commitments: list[dict[str, str]]
    episodes: list[dict[str, Any]]

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Organised:
        return cls(
            para_bucket=data["para"]["bucket"],
            para_ref=data["para"]["ref"].strip(),
            entities=data["entities"],
            facts=data["facts"],
            links=data["links"],
            tasks=data["tasks"],
            commitments=data["commitments"],
            episodes=data["episodes"],
        )


class Organiser(Protocol):
    async def organise(self, note: NoteInput) -> Organised | None: ...


def render_input(note: NoteInput) -> str:
    known = (
        "\n".join(
            f"- {e.name} ({e.type})"
            + (f"; also called {', '.join(e.aliases)}" if e.aliases else "")
            + (f"; current facts: {'; '.join(f'{p} = {v}' for p, v in e.facts)}" if e.facts else "")
            for e in note.known_entities
        )
        or "(none)"
    )
    refs = ", ".join(note.para_refs) or "(none yet)"
    when = note.date.isoformat() if note.date else "unknown"
    return (
        f"<known_entities>\n{known}\n</known_entities>\n"
        f"<projects_and_areas_in_use>{refs}</projects_and_areas_in_use>\n"
        f"<note_title>{note.title}</note_title>\n<note_date>{when}</note_date>\n"
        f"<note>\n{note.body[:MAX_NOTE_CHARS]}\n</note>"
    )


class ClaudeOrganiser:
    def __init__(self, client: AsyncAnthropic, model: str) -> None:
        self._client = client
        self._model = model
        self.prompt = load_prompt("organise")

    async def organise(self, note: NoteInput) -> Organised | None:
        started = time.monotonic()
        async with self._client.messages.stream(
            model=self._model,
            max_tokens=16_000,
            system=[
                {"type": "text", "text": self.prompt.text, "cache_control": {"type": "ephemeral"}}
            ],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": render_input(note)}],
        ) as stream:
            message = await stream.get_final_message()
        usage_meter.record("organise", message, started, self.prompt.id)
        if message.stop_reason in ("refusal", "max_tokens"):
            return None
        raw = "".join(b.text for b in message.content if b.type == "text")
        return Organised.from_json(json.loads(raw))
