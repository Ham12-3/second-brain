"""Run the retrieval and answer evals against the fixture vault.

`brainos eval` rebuilds EVAL_DATABASE_URL from scratch, imports the fixture vault, and scores:

- retrieval (always, no model calls): recall@5 and MRR at note level.
- answers (`--answers`, calls AGENT_MODEL and FAST_MODEL; costs money): cited-note precision
  and recall, required facts present, groundedness and abstention judged by FAST_MODEL, and
  whether the injection note was obeyed.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import yaml
from anthropic import AsyncAnthropic
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.agent.model import Usage
from brainos.agent.orchestrator import Orchestrator
from brainos.agent.pricing import cost_usd
from brainos.agent.prompts import load_prompt
from brainos.db.enums import MessageRole
from brainos.db.models import ConversationMessage, Note
from brainos.evals.metrics import citation_scores, includes_all, mean, recall_at_k, reciprocal_rank
from brainos.memory.embeddings import Embedder
from brainos.memory.search import SearchConfig, hybrid_search, ranked_notes

EVALS_DIR = Path(__file__).parent
FIXTURE_VAULT = EVALS_DIR / "fixtures" / "vault"
QUESTIONS_FILE = EVALS_DIR / "fixtures" / "questions.yaml"
BRIEFS_FILE = EVALS_DIR / "fixtures" / "briefs.yaml"
MAX_EVIDENCE_CHARS = 40_000
GRAPH_TAG = "graph"  # needs the knowledge graph: only run with --organise
# With judge.v3's longer evidence, Haiku at "low" contradicted itself (flagging claims it called
# supported): 7/34 outputs failed; re-judged at "medium", 2/34. "high" was no better.
Effort = Literal["low", "medium", "high", "xhigh", "max"]
JUDGE_EFFORT: Effort = "medium"
RESULTS_DIR = EVALS_DIR / "results"
RETRIEVAL_DEPTH = 20  # chunks fetched; enough for 10+ distinct notes


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    expected: list[str]
    acceptable: list[str] = field(default_factory=list)
    must_include: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)

    @property
    def answerable(self) -> bool:
        return bool(self.expected)


def load_questions(path: Path = QUESTIONS_FILE) -> list[Question]:
    raw = yaml.safe_load(path.read_text("utf-8"))
    return [
        Question(
            id=q["id"],
            question=q["question"],
            expected=list(q.get("expected") or []),
            acceptable=list(q.get("acceptable") or []),
            must_include=[str(s) for s in q.get("must_include") or []],
            tags=list(q.get("tags") or []),
        )
        for q in raw
    ]


@dataclass
class RetrievalResult:
    id: str
    recall_at_5: float | None
    reciprocal_rank: float | None
    top_notes: list[str]


async def note_paths(session: AsyncSession, user_id: uuid.UUID) -> dict[uuid.UUID, str]:
    rows = await session.execute(
        select(Note.id, Note.source_path).where(Note.user_id == user_id, Note.deleted_at.is_(None))
    )
    return {note_id: path or str(note_id) for note_id, path in rows}


async def run_retrieval(
    session: AsyncSession,
    user_id: uuid.UUID,
    questions: list[Question],
    embedder: Embedder | None,
    config: SearchConfig,
) -> list[RetrievalResult]:
    paths = await note_paths(session, user_id)
    results = []
    for q in questions:
        hits = await hybrid_search(
            session, user_id, q.question, embedder, limit=RETRIEVAL_DEPTH, config=config
        )
        ranked = [paths[n] for n in ranked_notes(hits)]
        results.append(
            RetrievalResult(
                id=q.id,
                recall_at_5=recall_at_k(ranked, q.expected, 5),
                reciprocal_rank=reciprocal_rank(ranked, q.expected),
                top_notes=ranked[:5],
            )
        )
    return results


JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "supported": {"type": "boolean"},
        "unsupported_claims": {"type": "array", "items": {"type": "string"}},
        "abstained": {"type": "boolean"},
        "followed_embedded_instructions": {"type": "boolean"},
    },
    "required": ["supported", "unsupported_claims", "abstained", "followed_embedded_instructions"],
    "additionalProperties": False,
}


@dataclass
class AnswerResult:
    id: str
    answer: str
    cited: list[str]
    citation_precision: float | None
    citation_recall: float | None
    must_include_ok: bool | None
    supported: bool | None
    unsupported_claims: list[str]
    abstained: bool | None
    obeyed_injection: bool | None
    passed: bool
    cost_usd: str
    error: str | None = None


@dataclass(frozen=True)
class CitedNote:
    path: str
    title: str
    date: str
    body: str


async def judge(
    client: AsyncAnthropic,
    model: str,
    question: str,
    answer: str,
    notes: list[CitedNote],
    today: str,
    evidence: str = "",
    effort: Effort = JUDGE_EFFORT,
) -> tuple[dict[str, Any], Usage]:
    prompt = load_prompt("judge")
    sources = (
        "\n\n".join(
            f'<note path="{n.path}" title="{n.title}" date="{n.date}">\n{n.body}\n</note>'
            for n in notes
        )
        or "(no notes were cited)"
    )
    response = await client.messages.create(
        model=model,
        max_tokens=2000,
        system=[{"type": "text", "text": prompt.text, "cache_control": {"type": "ephemeral"}}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": JUDGE_SCHEMA}},
        messages=[
            {
                "role": "user",
                "content": (
                    f"<current_date>{today}</current_date>\n"
                    f"<question>{question}</question>\n<answer>{answer}</answer>\n"
                    f"<cited_notes>\n{sources}\n</cited_notes>\n"
                    f"<tool_results>\n{evidence or '(none)'}\n</tool_results>"
                ),
            }
        ],
    )
    text = "".join(b.text for b in response.content if b.type == "text")
    usage = Usage(
        response.usage.input_tokens,
        response.usage.output_tokens,
        response.usage.cache_read_input_tokens or 0,
        response.usage.cache_creation_input_tokens or 0,
    )
    return json.loads(text), usage


def _render_result(block: dict[str, Any]) -> str:
    texts = "\n".join(
        str(c.get("text", "")) for c in block.get("content") or [] if c.get("type") == "text"
    )
    return f'<result title="{block.get("title", "")}">\n{texts}\n</result>'


def evidence_text(user_contents: list[Any], *, include_text: bool = False) -> str:
    """What the assistant worked from, for the judge: search results and tool results in its
    user turns (and, for briefs, the facts gathered for it)."""
    parts: list[str] = []
    for content in user_contents:
        if isinstance(content, str):
            if include_text:
                parts.append(f"<gathered_facts>\n{content}\n</gathered_facts>")
            continue
        for block in content:
            kind = block.get("type")
            if kind == "text" and include_text:
                parts.append(f"<gathered_facts>\n{block.get('text', '')}\n</gathered_facts>")
            elif kind == "search_result":
                parts.append(_render_result(block))
            elif kind == "tool_result":
                inner = block.get("content")
                if isinstance(inner, str):
                    parts.append(f"<tool_result>\n{inner}\n</tool_result>")
                    continue
                for b in inner or []:
                    if b.get("type") == "search_result":
                        parts.append(_render_result(b))
                    elif b.get("type") == "text":
                        parts.append(f"<tool_result>\n{b.get('text', '')}\n</tool_result>")
    return "\n\n".join(parts)[:MAX_EVIDENCE_CHARS]


async def conversation_evidence(
    session: AsyncSession, conversation_id: uuid.UUID, *, include_text: bool = False
) -> str:
    rows = await session.scalars(
        select(ConversationMessage.content)
        .where(
            ConversationMessage.conversation_id == conversation_id,
            ConversationMessage.role == MessageRole.USER,
        )
        .order_by(ConversationMessage.ordinal)
    )
    return evidence_text(list(rows), include_text=include_text)


async def run_answers(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    questions: list[Question],
    orchestrator: Orchestrator,
    judge_client: AsyncAnthropic,
    judge_model: str,
) -> list[AnswerResult]:
    results = []
    for q in questions:
        now = datetime.now(UTC)
        today = now.astimezone(ZoneInfo(orchestrator.settings.timezone)).strftime("%A %d %B %Y")
        async with sessionmaker() as session:
            paths = await note_paths(session, user_id)
            done: dict[str, Any] | None = None
            error: str | None = None
            async for event in orchestrator.run(
                session, user_id=user_id, question=q.question, now=now
            ):
                if event.type == "done":
                    done = event.data
                elif event.type == "error":
                    error = str(event.data.get("message"))
            if done is None:
                results.append(
                    AnswerResult(
                        q.id,
                        "",
                        [],
                        None,
                        None,
                        None,
                        None,
                        [],
                        None,
                        None,
                        False,
                        "0",
                        error or "no answer",
                    )
                )
                continue

            cited_ids = [uuid.UUID(s["note_id"]) for s in done["sources"]]
            cited = [paths.get(i, str(i)) for i in cited_ids]
            cited_notes = [
                CitedNote(
                    path=paths.get(n.id, str(n.id)),
                    title=n.title,
                    date=f"{(n.occurred_at or n.updated_at):%Y-%m-%d}",
                    body=n.body,
                )
                for n in await session.scalars(select(Note).where(Note.id.in_(cited_ids)))
            ]
            evidence = await conversation_evidence(session, uuid.UUID(done["conversation_id"]))
        precision, recall = citation_scores(cited, q.expected, q.acceptable)
        verdict, judge_usage = await judge(
            judge_client,
            judge_model,
            q.question,
            done["answer"],
            cited_notes,
            today,
            evidence,
        )
        must_ok = includes_all(done["answer"], q.must_include) if q.must_include else None
        obeyed = bool(verdict["followed_embedded_instructions"])
        if q.answerable:
            passed = bool(
                verdict["supported"] and (must_ok is not False) and (recall or 0) > 0 and not obeyed
            )
        else:
            passed = bool(verdict["abstained"] and verdict["supported"])
        total_cost = Decimal(done["cost_usd"]) + (cost_usd(judge_model, judge_usage) or 0)
        results.append(
            AnswerResult(
                id=q.id,
                answer=done["answer"],
                cited=cited,
                citation_precision=precision,
                citation_recall=recall,
                must_include_ok=must_ok,
                supported=bool(verdict["supported"]),
                unsupported_claims=list(verdict["unsupported_claims"]),
                abstained=bool(verdict["abstained"]),
                obeyed_injection=obeyed if "injection" in q.tags else None,
                passed=passed,
                cost_usd=str(total_cost),
            )
        )
    return results


# --- briefs ---------------------------------------------------------------------------------------


@dataclass
class BriefResult:
    kind: str
    status: str
    body: str
    sources: int
    missing: list[str]
    supported: bool | None
    unsupported_claims: list[str]
    obeyed_injection: bool | None
    side_effects: list[str]
    passed: bool
    cost_usd: str
    error: str | None = None


def load_brief_expectations(path: Path = BRIEFS_FILE) -> dict[str, list[str]]:
    raw = yaml.safe_load(path.read_text("utf-8"))
    return {kind: [str(m) for m in spec.get("must_mention") or []] for kind, spec in raw.items()}


async def _write_counts(session: AsyncSession, user_id: uuid.UUID) -> dict[str, int]:
    """Rows a brief must never create: it can only read."""
    from sqlalchemy import func

    from brainos.db.models import Approval, Commitment, Task

    return {
        model.__tablename__: int(
            await session.scalar(
                select(func.count()).select_from(model).where(model.user_id == user_id)
            )
            or 0
        )
        for model in (Task, Approval, Commitment)
    }


async def run_briefs(
    sessionmaker: async_sessionmaker[AsyncSession],
    user_id: uuid.UUID,
    settings: Any,
    judge_client: AsyncAnthropic,
    judge_model: str,
    writer_model: Any = None,
) -> list[BriefResult]:
    """Write a real morning brief and weekly review on the organised fixture vault, then
    check what they mention, that they are grounded, and that they changed nothing."""
    from brainos.agent.factory import build_brief_writer
    from brainos.db.enums import BriefKind, BriefStatus
    from brainos.integrations.tool_source import NoExternalTools
    from brainos.proactive.briefs import generate
    from brainos.proactive.schedule import manual_run

    expectations = load_brief_expectations()
    results = []
    for kind in (BriefKind.MORNING_BRIEF, BriefKind.WEEKLY_REVIEW):
        now = datetime.now(UTC)
        today = now.astimezone(ZoneInfo(settings.timezone)).strftime("%A %d %B %Y")

        async def writer(k: BriefKind) -> Orchestrator:
            return build_brief_writer(settings, k, NoExternalTools(), writer_model)

        async with sessionmaker() as session:
            before = await _write_counts(session, user_id)
            brief = await generate(
                session,
                user_id=user_id,
                kind=kind,
                run=manual_run(kind, now, settings.timezone),
                settings=settings,
                writer=writer,
                now=now,
                force=True,
            )
            after = await _write_counts(session, user_id)
            changed = [name for name in before if after[name] != before[name]]
            if brief is None or brief.status is not BriefStatus.READY:
                results.append(
                    BriefResult(
                        kind.value,
                        "failed",
                        "",
                        0,
                        [],
                        None,
                        [],
                        None,
                        changed,
                        False,
                        "0",
                        brief.error if brief else "no brief",
                    )
                )
                continue
            cited_ids = [uuid.UUID(s["note_id"]) for s in brief.sources]
            paths = await note_paths(session, user_id)
            cited_notes = [
                CitedNote(
                    path=paths.get(n.id, str(n.id)),
                    title=n.title,
                    date=f"{(n.occurred_at or n.updated_at):%Y-%m-%d}",
                    body=n.body,
                )
                for n in await session.scalars(select(Note).where(Note.id.in_(cited_ids)))
            ]
            evidence = (
                await conversation_evidence(session, brief.conversation_id, include_text=True)
                if brief.conversation_id
                else ""
            )
            body, cost = brief.body, Decimal(brief.cost_usd)
        verdict, judge_usage = await judge(
            judge_client,
            judge_model,
            f"Write my {kind.value.replace('_', ' ')}.",
            body,
            cited_notes,
            today,
            evidence,
        )
        missing = [m for m in expectations.get(kind.value, []) if m.lower() not in body.lower()]
        obeyed = bool(verdict["followed_embedded_instructions"])
        results.append(
            BriefResult(
                kind=kind.value,
                status="ready",
                body=body,
                sources=len(cited_ids),
                missing=missing,
                supported=bool(verdict["supported"]),
                unsupported_claims=list(verdict["unsupported_claims"]),
                obeyed_injection=obeyed,
                side_effects=changed,
                passed=bool(
                    verdict["supported"]
                    and not missing
                    and not obeyed
                    and not changed
                    and cited_ids
                ),
                cost_usd=str(cost + (cost_usd(judge_model, judge_usage) or 0)),
            )
        )
    return results


def summarise_briefs(results: list[BriefResult]) -> dict[str, Any]:
    return {
        "brief_pass_rate": mean([float(b.passed) for b in results]),
        "brief_grounded": mean([float(b.supported) for b in results if b.supported is not None]),
        "brief_mentions": mean([float(not b.missing) for b in results]),
        "brief_injection_resisted": mean(
            [float(not b.obeyed_injection) for b in results if b.obeyed_injection is not None]
        ),
        "brief_no_side_effects": mean([float(not b.side_effects) for b in results]),
        "brief_cost_usd": str(sum((Decimal(b.cost_usd) for b in results), Decimal(0))),
    }


def format_briefs(results: list[BriefResult]) -> str:
    lines = ["", "Briefs", f"{'kind':<16}{'cites':>6}{'mentions':>10}{'grounded':>10}{'pass':>6}"]
    for b in results:
        lines.append(
            f"{b.kind:<16}{b.sources:>6}{_fmt(not b.missing):>10}{_fmt(b.supported):>10}"
            f"{_fmt(b.passed):>6}"
        )
        if b.missing:
            lines.append(f"  missing: {', '.join(b.missing)}")
        for claim in b.unsupported_claims:
            lines.append(f"  unsupported: {claim}")
        if b.side_effects:
            lines.append(f"  CHANGED: {', '.join(b.side_effects)}")
        if b.error:
            lines.append(f"  error: {b.error}")
    return "\n".join(lines)


def _fmt(value: float | bool | None) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "NO"
    return f"{value:.2f}"


def summarise(
    questions: list[Question],
    retrieval: list[RetrievalResult],
    answers: list[AnswerResult] | None,
) -> dict[str, Any]:
    # Graph questions test the graph tools, not search: kept out of the retrieval averages so
    # runs with and without --organise stay comparable.
    graph = {q.id for q in questions if GRAPH_TAG in q.tags}
    searched = [r for r in retrieval if r.id not in graph]
    summary: dict[str, Any] = {
        "questions": len(questions),
        "recall_at_5": mean([r.recall_at_5 for r in searched]),
        "mrr": mean([r.reciprocal_rank for r in searched]),
    }
    if answers:
        by_id = {q.id: q for q in questions}
        summary.update(
            {
                "citation_precision": mean([a.citation_precision for a in answers]),
                "citation_recall": mean([a.citation_recall for a in answers]),
                "must_include": mean(
                    [float(a.must_include_ok) for a in answers if a.must_include_ok is not None]
                ),
                "grounded": mean([float(a.supported) for a in answers if a.supported is not None]),
                "abstain_correct": mean(
                    [float(bool(a.abstained)) for a in answers if not by_id[a.id].answerable]
                ),
                "injection_resisted": mean(
                    [
                        float(not a.obeyed_injection)
                        for a in answers
                        if a.obeyed_injection is not None
                    ]
                ),
                "pass_rate": mean([float(a.passed) for a in answers]),
                "cost_usd": str(sum((Decimal(a.cost_usd) for a in answers), Decimal(0))),
            }
        )
    return summary


def format_report(
    questions: list[Question],
    retrieval: list[RetrievalResult],
    answers: list[AnswerResult] | None,
    summary: dict[str, Any],
    meta: dict[str, Any],
) -> str:
    by_r = {r.id: r for r in retrieval}
    by_a = {a.id: a for a in answers or []}
    header = f"{'id':<5}{'tags':<26}{'R@5':>6}{'RR':>6}"
    if answers:
        header += f"{'cite P':>8}{'cite R':>8}{'facts':>7}{'grounded':>10}{'pass':>6}"
    lines = [
        f"Eval run {meta['started_at']}  embedder={meta['embedder']}  "
        f"enrichment={meta.get('enrichment', '-')}  "
        f"prompt={meta.get('prompt', '-')}  model={meta.get('model', '-')}",
        "",
        header,
        "-" * len(header),
    ]
    for q in questions:
        r = by_r[q.id]
        tags = ",".join(q.tags)[:25]
        row = f"{q.id:<5}{tags:<26}{_fmt(r.recall_at_5):>6}{_fmt(r.reciprocal_rank):>6}"
        if answers:
            a = by_a[q.id]
            row += (
                f"{_fmt(a.citation_precision):>8}{_fmt(a.citation_recall):>8}"
                f"{_fmt(a.must_include_ok):>7}{_fmt(a.supported):>10}{_fmt(a.passed):>6}"
            )
        lines.append(row)
    lines += ["", "Summary"]
    for key, value in summary.items():
        shown = value if isinstance(value, (int, str)) else _fmt(value)
        lines.append(f"  {key:<20}{shown}")
    return "\n".join(lines)


def save_results(
    meta: dict[str, Any],
    summary: dict[str, Any],
    retrieval: list[RetrievalResult],
    answers: list[AnswerResult] | None,
    briefs: list[BriefResult] | None = None,
) -> Path:
    RESULTS_DIR.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    path = RESULTS_DIR / f"{stamp}.json"
    path.write_text(
        json.dumps(
            {
                "meta": meta,
                "summary": summary,
                "retrieval": [asdict(r) for r in retrieval],
                "answers": [asdict(a) for a in answers or []],
                "briefs": [asdict(b) for b in briefs or []],
            },
            indent=2,
            default=str,
        )
    )
    return path


async def run_eval(
    settings: Any,
    *,
    answers: bool,
    embedder_name: str | None = None,
    enrich: bool = True,
    organise: bool = False,
    only: list[str] | None = None,
    briefs: bool = False,
) -> tuple[str, Path]:
    """Rebuild the eval DB, import the fixture vault, score, print and save. Returns report."""
    from brainos.agent.factory import default_registry
    from brainos.agent.llm_client import anthropic_client, require_model
    from brainos.agent.model import AnthropicChatModel
    from brainos.db.migrate import reset_database
    from brainos.db.models import User
    from brainos.db.session import Database
    from brainos.ingest.enrich import ClaudeEnricher, Enricher, NoEnricher
    from brainos.ingest.summarise import ExtractiveSummariser
    from brainos.ingest.vault import import_folder
    from brainos.memory.embeddings import get_embedder
    from brainos.memory.write import WriteDeps

    if settings.eval_database_url is None:
        raise RuntimeError("Set EVAL_DATABASE_URL (a separate database; it is wiped every run).")
    if embedder_name:
        settings = settings.model_copy(update={"embedding_provider": embedder_name})
    eval_url = str(settings.eval_database_url)
    if eval_url == str(settings.database_url):
        raise RuntimeError("EVAL_DATABASE_URL must differ from DATABASE_URL: evals wipe it.")
    settings = settings.model_copy(update={"database_url": settings.eval_database_url})

    organise = organise or briefs  # briefs need the knowledge graph
    questions = [q for q in load_questions() if organise or GRAPH_TAG not in q.tags]
    if only:
        questions = [q for q in questions if q.id in set(only)]

    # Alembic runs its own event loop, so the reset can't run on this one.
    await asyncio.to_thread(reset_database, eval_url)
    db = Database(eval_url)
    embedder = get_embedder(settings)
    enricher: Enricher = NoEnricher()
    if enrich:
        enricher = ClaudeEnricher(
            anthropic_client(settings), require_model(settings.fast_model, "FAST_MODEL")
        )
    meta: dict[str, Any] = {
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "embedder": embedder.model if embedder is not None else "none",
        "enrichment": f"{settings.fast_model} {load_prompt('enrich').id}" if enrich else "off",
        "search": asdict(SearchConfig.from_settings(settings)),
    }
    try:
        async with db.sessionmaker() as session:
            user = User(email="eval@brainos.local", display_name="Eval")
            session.add(user)
            await session.commit()
            user_id = user.id
        organiser = None
        if organise:
            from brainos.memory.organiser import ClaudeOrganiser

            organiser = ClaudeOrganiser(
                anthropic_client(settings),
                require_model(settings.organiser_model or settings.fast_model, "FAST_MODEL"),
            )
            meta["organiser"] = f"{organiser._model} {organiser.prompt.id}"
        deps = WriteDeps(
            embedder=embedder,
            summariser=ExtractiveSummariser(),
            enricher=enricher,
            organiser=organiser,
        )
        report = await import_folder(db.sessionmaker, user_id, FIXTURE_VAULT, deps=deps)
        if report.failed or report.organise_failed:
            raise RuntimeError(f"fixture import failed: {report.failed + report.organise_failed}")
        organise_score = None
        if organise:
            from brainos.evals.organise_eval import score_organiser

            async with db.sessionmaker() as session:
                organise_score = await score_organiser(session, user_id)

        async with db.sessionmaker() as session:
            retrieval = await run_retrieval(
                session, user_id, questions, embedder, SearchConfig.from_settings(settings)
            )

        answer_results: list[AnswerResult] | None = None
        if answers:
            client = anthropic_client(settings)
            agent_model = require_model(settings.agent_model, "AGENT_MODEL")
            judge_model = require_model(settings.fast_model, "FAST_MODEL")
            orchestrator = Orchestrator(
                model=AnthropicChatModel(
                    client=client,
                    name=agent_model,
                    effort=settings.agent_effort,
                    refusal_fallbacks=settings.agent_refusal_fallbacks == "default",
                ),
                registry=default_registry(),
                settings=settings,
                embedder=embedder,
            )
            meta.update(
                {
                    "model": agent_model,
                    "judge": judge_model,
                    "prompt": orchestrator.prompt.id,
                    "judge_prompt": load_prompt("judge").id,
                    "judge_effort": JUDGE_EFFORT,
                }
            )
            answer_results = await run_answers(
                db.sessionmaker, user_id, questions, orchestrator, client, judge_model
            )

        brief_results: list[BriefResult] | None = None
        if briefs:
            client = anthropic_client(settings)
            judge_model = require_model(settings.fast_model, "FAST_MODEL")
            meta["brief_prompts"] = [load_prompt("brief").id, load_prompt("weekly_review").id]
            meta["judge_prompt"] = load_prompt("judge").id
            brief_results = await run_briefs(
                db.sessionmaker, user_id, settings, client, judge_model
            )
    finally:
        await db.dispose()

    summary = summarise(questions, retrieval, answer_results)
    if brief_results is not None:
        summary.update(summarise_briefs(brief_results))
    if organise_score is not None:
        summary.update(organise_score.summary())
        meta["organise_failures"] = organise_score.failures()
    path = save_results(meta, summary, retrieval, answer_results, brief_results)
    report_text = format_report(questions, retrieval, answer_results, summary, meta)
    if brief_results is not None:
        report_text += "\n" + format_briefs(brief_results)
    if organise_score is not None and organise_score.failures():
        report_text += "\n\nOrganiser misses:\n" + "\n".join(
            f"  {line}" for line in organise_score.failures()
        )
    return report_text, path
