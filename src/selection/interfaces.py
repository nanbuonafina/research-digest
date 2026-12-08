"""Selection-engine contract.

The pipeline only knows this protocol: it hands over the eligible candidates
(already restricted to *unsent* papers by the repository) plus the criteria,
and receives an ordered list of ``DigestEntry``. Replacing the V1 rule-based
engine with an ML-based one means writing another class that satisfies
``SelectionEngine`` and wiring it in ``src.workflows.context.build_context``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from src.domain.models import DigestEntry, Paper


@dataclass(frozen=True)
class SelectionCriteria:
    categories: tuple[str, ...]
    published_since: datetime
    max_papers: int
    keywords: tuple[str, ...] = ()
    keyword_mode: Literal["all", "boost"] = "boost"
    profile_text: str | None = None


@dataclass(frozen=True)
class SelectionResult:
    entries: list[DigestEntry]
    candidates_considered: int
    strategy: str
    filtered_out: dict[str, int] = field(default_factory=dict)


class SelectionEngine(Protocol):
    @property
    def strategy(self) -> str:
        """Identifier stored in digest_history.selection_strategy (e.g. 'baseline/keyword-1')."""
        ...

    def select(self, candidates: Sequence[Paper], criteria: SelectionCriteria) -> SelectionResult:
        """Deterministically choose and order papers for a digest."""
        ...
