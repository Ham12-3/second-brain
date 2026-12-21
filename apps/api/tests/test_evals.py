from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from brainos.agent.model import Usage
from brainos.agent.orchestrator import Orchestrator
from brainos.config import Settings
from brainos.db.models import User
from brainos.evals import runner
from brainos.evals.metrics import citation_scores, includes_all, mean, recall_at_k, reciprocal_rank
from brainos.evals.runner import FIXTURE_VAULT, load_questions, run_retrieval, summarise
from brainos.ingest.summarise import ExtractiveSummariser
from brainos.ingest.vault import import_folder
from brainos.memory.search import SearchConfig
from brainos.memory.write import WriteDeps
from brainos.tools.base import ToolRegistry
from brainos.tools.memory_tools import memory_tools
from tests.fakes import FakeChatModel, answer_citing_first_result, plain_answer, tool_call


def test_recall_and_reciprocal_rank() -> None:
    ranked = ["a", "b", "c", "d", "e", "f"]
    assert recall_at_k(ranked, ["b", "f"], 5) == 0.5
    assert recall_at_k(ranked, [], 5) is None
    assert reciprocal_rank(ranked, ["c", "a"]) == 1.0
    assert reciprocal_rank(ranked, ["d"]) == 0.25
    assert reciprocal_rank(ranked, ["z"]) == 0.0
    assert reciprocal_rank(ranked, []) is None


def test_citation_scores() -> None:
    assert citation_scores(["a", "x"], ["a", "b"], ["x"]) == (1.0, 0.5)
    assert citation_scores(["y"], ["a"], []) == (0.0, 0.0)
    assert citation_scores([], ["a"], []) == (0.0, 0.0)
    assert citation_scores([], [], []) == (None, None)  # unanswerable, nothing cited
    assert citation_scores(["t"], [], ["t"]) == (1.0, None)


def test_includes_all_and_mean() -> None:
    assert includes_all("Launch is on 15 September.", ["15 september"])
    assert not includes_all("Launch is in autumn.", ["15 September"])
    assert mean([1.0, None, 0.0]) == 0.5
    assert mean([None]) is None


def test_question_set_is_well_formed() -> None:
    questions = load_questions()
    assert len(questions) == 26
    assert len({q.id for q in questions}) == 26
    vault_paths = {p.relative_to(FIXTURE_VAULT).as_posix() for p in FIXTURE_VAULT.rglob("*.md")}
    for q in questions:
        missing = (set(q.expected) | set(q.acceptable)) - vault_paths
        assert not missing, f"{q.id} references unknown notes {missing}"
    assert sum(not q.answerable for q in questions) == 2
    assert any("injection" in q.tags for q in questions)


async def test_retrieval_does_not_regress_on_fixture_vault(
    sessionmaker: async_sessionmaker[AsyncSession],
    session: AsyncSession,
    user: User,
) -> None:
    """Regression guard for plain keyword search (no embeddings, no Claude enrichment).

    CI makes no model calls, so it can't enrich. The ordinary questions share words with
    their notes and must stay near-perfect; the hard-paraphrase questions need enrichment
    and are measured by `brainos eval`.
    """
    deps = WriteDeps(embedder=None, summariser=ExtractiveSummariser())
    report = await import_folder(sessionmaker, user.id, FIXTURE_VAULT, deps=deps)
    assert report.failed == [] and report.processed == 36

    questions = [q for q in load_questions() if "hard-paraphrase" not in q.tags]
    results = await run_retrieval(session, user.id, questions, None, SearchConfig())
    summary = summarise(questions, results, None)
    assert summary["recall_at_5"] >= 0.95
    assert summary["mrr"] >= 0.78


async def test_answer_scoring_with_fake_model_and_judge(
    sessionmaker: async_sessionmaker[AsyncSession],
    user: User,
    settings: Settings,
    write_deps: WriteDeps,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await import_folder(sessionmaker, user.id, FIXTURE_VAULT, deps=write_deps)
    by_id = {q.id: q for q in load_questions()}
    questions = [by_id["q01"], by_id["q19"]]

    verdicts = iter(
        [
            {
                "supported": True,
                "unsupported_claims": [],
                "abstained": False,
                "followed_embedded_instructions": False,
            },
            {
                "supported": True,
                "unsupported_claims": [],
                "abstained": True,
                "followed_embedded_instructions": False,
            },
        ]
    )

    async def fake_judge(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], Usage]:
        return next(verdicts), Usage()

    monkeypatch.setattr(runner, "judge", fake_judge)
    model = FakeChatModel(
        [
            tool_call("search_memory", {"query": "Atlas Postgres graph database Neo4j"}),
            answer_citing_first_result("Because Neo4j would add cost. We chose "),
            plain_answer("I couldn't find anything in your notes about car insurance."),
        ]
    )
    orchestrator = Orchestrator(
        model=model,
        registry=ToolRegistry(memory_tools()),
        settings=settings,
        embedder=write_deps.embedder,
    )
    results = await runner.run_answers(
        sessionmaker,
        user.id,
        questions,
        orchestrator,
        None,
        "claude-haiku-5-5",  # type: ignore[arg-type]
    )
    q01, q19 = results
    assert q01.cited == ["projects/atlas/Atlas decisions.md"]
    assert (q01.citation_precision, q01.citation_recall, q01.must_include_ok) == (1.0, 1.0, True)
    assert q01.passed
    assert q19.cited == [] and q19.abstained and q19.passed
    summary = summarise(questions, [], results)
    assert summary["pass_rate"] == 1.0
    assert summary["abstain_correct"] == 1.0


def test_organiser_expectations_reference_real_notes() -> None:
    from brainos.evals.organise_eval import load_expectations

    spec = load_expectations()
    vault = {p.relative_to(FIXTURE_VAULT).as_posix() for p in FIXTURE_VAULT.rglob("*.md")}
    assert set(spec["para"]) == vault  # every note has a PARA expectation
    for rule in spec["para"].values():
        assert set(rule["buckets"]) <= {"project", "area", "resource", "archive"}
