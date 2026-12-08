"""Ranking contract.

A *ranker* assigns a relevance score to each candidate paper. It does not
decide how many papers go into a digest (that is the selection engine's job)
and it does not evaluate itself (that is ``src.evaluation``'s job): score,
selection and evaluation are kept separate on purpose.

V1 ships ``KeywordRanker`` (deterministic keyword matching, ``baseline.py``).
V2 is expected to add e.g. ``TfidfRanker`` (scikit-learn, cosine similarity
against the interest profile) and V3 an ``EmbeddingRanker``. Any of them can be
plugged into ``BaselineSelectionEngine`` or a new engine without touching the
collector, the digest generator or the pipeline. See docs/future_ml.md.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from src.domain.models import Paper


@dataclass(frozen=True)
class ScoredPaper:
    paper: Paper
    score: float
    matched_keywords: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class RankingContext:
    """Inputs a ranker may use. Future rankers can read the profile text or
    feedback history; the baseline only uses keywords."""

    keywords: tuple[str, ...] = ()
    profile_text: str | None = None


class Ranker(Protocol):
    name: str
    version: str

    def rank(self, papers: Sequence[Paper], context: RankingContext) -> list[ScoredPaper]:
        """Return all papers scored and sorted best-first. Must be deterministic."""
        ...
