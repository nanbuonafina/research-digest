"""Recommendation contracts (V4). No implementation in V1 — see docs/future_ml.md.

A recommender combines content relevance (a ``Ranker``) with the user's
history (feedback, what was sent/read) to produce personalized suggestions.
To plug it into the daily pipeline, wrap it in a class satisfying
``src.selection.interfaces.SelectionEngine``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

from src.domain.models import Paper
from src.ranking.interfaces import ScoredPaper


@dataclass(frozen=True)
class UserSignal:
    arxiv_id: str
    kind: Literal["relevant", "not_relevant", "sent", "opened", "read"]
    at: datetime
    weight: float = 1.0


class Recommender(Protocol):
    name: str
    version: str

    def recommend(
        self, candidates: Sequence[Paper], history: Sequence[UserSignal], k: int
    ) -> list[ScoredPaper]: ...
