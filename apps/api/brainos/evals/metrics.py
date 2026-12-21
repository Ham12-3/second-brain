"""Pure metric functions for retrieval and answer evals."""

from __future__ import annotations

from collections.abc import Sequence


def recall_at_k(ranked: Sequence[str], expected: Sequence[str], k: int = 5) -> float | None:
    """Share of expected items in the top k. None when nothing is expected."""
    if not expected:
        return None
    top = set(ranked[:k])
    return sum(1 for e in expected if e in top) / len(expected)


def reciprocal_rank(ranked: Sequence[str], expected: Sequence[str]) -> float | None:
    """1/rank of the first expected item (0 if absent). None when nothing is expected."""
    if not expected:
        return None
    wanted = set(expected)
    for rank, item in enumerate(ranked, start=1):
        if item in wanted:
            return 1.0 / rank
    return 0.0


def citation_scores(
    cited: Sequence[str], expected: Sequence[str], acceptable: Sequence[str]
) -> tuple[float | None, float | None]:
    """(precision, recall) of the notes an answer cites.

    Precision counts expected and acceptable notes as correct. Recall is over expected only.
    For unanswerable questions recall is None, and precision is None if nothing was cited.
    """
    cited_set = set(cited)
    ok = set(expected) | set(acceptable)
    precision = (len(cited_set & ok) / len(cited_set)) if cited_set else (0.0 if expected else None)
    recall = (len(cited_set & set(expected)) / len(set(expected))) if expected else None
    return precision, recall


def includes_all(answer: str, needles: Sequence[str]) -> bool:
    lowered = answer.lower()
    return all(n.lower() in lowered for n in needles)


def mean(values: Sequence[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None
