"""Evaluation contracts (V2). No implementation in V1 — see docs/future_ml.md.

Evaluation compares *rankings* produced by different strategies against the
manual labels in ``paper_feedback``. It is deliberately independent from
scoring (``src.ranking``) and from selection (``src.selection``): any ranker
can be evaluated offline on the same set of papers.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class LabeledSet:
    """Ground truth: arxiv_id -> is_relevant (latest manual judgement per paper)."""

    labels: Mapping[str, bool]
    profile_version: int | None = None


@dataclass(frozen=True)
class RankedList:
    """Output of one strategy over one candidate set, best first."""

    strategy: str
    arxiv_ids: Sequence[str]


@dataclass(frozen=True)
class EvaluationReport:
    strategy: str
    k: int
    metrics: Mapping[str, float] = field(default_factory=dict)  # e.g. precision@k, ndcg@k
    n_labeled: int = 0


class Metric(Protocol):
    name: str

    def compute(self, ranked: RankedList, truth: LabeledSet, k: int) -> float: ...


class Evaluator(Protocol):
    def evaluate(
        self, runs: Sequence[RankedList], truth: LabeledSet, k: int
    ) -> list[EvaluationReport]: ...
