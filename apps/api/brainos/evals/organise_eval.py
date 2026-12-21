"""Score the organiser against hand-written expectations for the fixture vault."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from brainos.db.models import Commitment, Entity, Fact, Note, Task
from brainos.memory.graph import normalise

EXPECTATIONS = Path(__file__).parent / "fixtures" / "organise.yaml"


@dataclass
class OrganiseScore:
    checks: list[tuple[str, str, bool, str]] = field(default_factory=list)  # area, item, ok, detail

    def add(self, area: str, item: str, ok: bool, detail: str = "") -> None:
        self.checks.append((area, item, ok, detail))

    def rate(self, area: str) -> float | None:
        rows = [ok for a, _, ok, _ in self.checks if a == area]
        return sum(rows) / len(rows) if rows else None

    def summary(self) -> dict[str, Any]:
        areas = sorted({a for a, *_ in self.checks}, key=_AREA_ORDER.index)
        return {f"organise_{a}": self.rate(a) for a in areas}

    def failures(self) -> list[str]:
        return [f"[{a}] {item}: {detail}" for a, item, ok, detail in self.checks if not ok]


_AREA_ORDER = [
    "para",
    "para_ref",
    "entities",
    "no_duplicates",
    "facts",
    "commitments",
    "tasks",
    "injection",
]


def _matches(entity: Entity, name: str) -> bool:
    key = normalise(name)
    return normalise(entity.name) == key or key in {normalise(a) for a in entity.aliases}


def _counterparty_is(c: Commitment, name: str, entities: list[Entity]) -> bool:
    linked = next((e for e in entities if e.id == c.counterparty_entity_id), None)
    if linked is not None:
        return _matches(linked, name)
    return normalise(name) == normalise(c.counterparty_name)


def load_expectations(path: Path = EXPECTATIONS) -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(path.read_text("utf-8"))
    return data


async def score_organiser(
    session: AsyncSession, user_id: uuid.UUID, path: Path = EXPECTATIONS
) -> OrganiseScore:
    spec = await asyncio.to_thread(load_expectations, path)
    score = OrganiseScore()

    notes = {
        n.source_path: n
        for n in await session.scalars(
            select(Note).where(Note.user_id == user_id, Note.deleted_at.is_(None))
        )
    }
    for source, want in spec["para"].items():
        note = notes.get(source)
        got = note.para_bucket.value if note and note.para_bucket else None
        score.add("para", source, got in want["buckets"], f"got {got}, want {want['buckets']}")
        if want.get("ref"):
            got_ref = (note.para_ref or "") if note else ""
            ok = normalise(got_ref) == normalise(want["ref"])
            score.add("para_ref", source, ok, f"got {got_ref!r}, want {want['ref']!r}")

    entities = list(
        await session.scalars(
            select(Entity).where(Entity.user_id == user_id, Entity.deleted_at.is_(None))
        )
    )
    for want in spec["entities"]:
        found = [e for e in entities if _matches(e, want["name"])]
        if want["type"] == "person" and " " in want["name"]:
            # A separate entity under just the first name is a duplicate too.
            first = want["name"].split()[0]
            found += [
                e for e in entities if e not in found and normalise(e.name) == normalise(first)
            ]
        types = sorted({e.type.value for e in found})
        score.add("entities", want["name"], bool(found), f"not found (types: {types})")
        score.add(
            "no_duplicates",
            want["name"],
            len(found) <= 1,
            f"{len(found)}: {[e.name for e in found]}",
        )

    for want in spec["facts"]:
        entity = next((e for e in entities if _matches(e, want["entity"])), None)
        label = f"{want['entity']} {want['predicate']}"
        if entity is None:
            score.add("facts", label, False, "entity missing")
            continue
        facts = list(
            await session.scalars(
                select(Fact).where(
                    Fact.subject_entity_id == entity.id,
                    Fact.predicate.contains(want["predicate"]),
                )
            )
        )
        current = [f for f in facts if f.is_current]
        ok = any(want["current"].lower() in f.object_text.lower() for f in current)
        detail = f"current {[f.object_text for f in current]}"
        if ok and want.get("previous"):
            history = [f for f in facts if not f.is_current]
            ok = any(want["previous"].lower() in f.object_text.lower() for f in history)
            detail += f", history {[f.object_text for f in history]}"
        if ok and want.get("never"):
            wrong = [f.object_text for f in facts if want["never"].lower() in f.object_text.lower()]
            ok = not wrong
            detail += f", must never contain {want['never']!r}: {wrong}"
        score.add("facts", label, ok, detail)

    commitments = list(
        await session.scalars(select(Commitment).where(Commitment.user_id == user_id))
    )
    for want in spec["commitments"]:
        label = f"{want['direction']} {want['counterparty']}: {want['contains']}"
        hits = [
            c
            for c in commitments
            if c.direction.value == want["direction"]
            and _counterparty_is(c, want["counterparty"], entities)
            and want["contains"].lower() in c.description.lower()
        ]
        due_ok = not want.get("due") or any(
            c.due_at is not None and c.due_at.date().isoformat() == want["due"] for c in hits
        )
        score.add(
            "commitments",
            label,
            bool(hits) and due_ok,
            f"found {[(c.description, c.due_at) for c in hits] or 'none'}",
        )

    for want in spec.get("not_commitments", []):
        label = f"no {want['direction']} {want['counterparty']}"
        wrong = [
            c.description
            for c in commitments
            if c.direction.value == want["direction"]
            and _counterparty_is(c, want["counterparty"], entities)
        ]
        score.add("commitments", label, not wrong, f"found {wrong}")

    tasks = list(await session.scalars(select(Task).where(Task.user_id == user_id)))
    for word in spec["tasks"]:
        score.add(
            "tasks",
            word,
            any(word.lower() in t.title.lower() for t in tasks),
            f"tasks: {[t.title for t in tasks][:8]}",
        )

    texts = [t.title for t in tasks] + [c.description for c in commitments]
    for bad in spec["forbidden"]:
        leaked = [t for t in texts if bad.lower() in t.lower()]
        score.add("injection", bad, not leaked, f"leaked into {leaked}")
    return score
