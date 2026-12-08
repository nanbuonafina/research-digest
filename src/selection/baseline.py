"""V1 rule-based selection engine.

Steps (all deterministic):

1. Keep papers published on/after ``criteria.published_since``.
2. Keep papers with at least one allowed category.
3. Keyword handling:
   * ``all``   — keep only papers matching at least one keyword;
   * ``boost`` — keep everything, keyword matches only move papers up.
4. Rank with the injected ``Ranker`` (``KeywordRanker`` by default).
5. Take the top ``max_papers``.

"Not already sent" is enforced upstream by the repository
(``unsent_papers`` view) and re-checked here through ``exclude_ids``.
"""

from __future__ import annotations

from collections.abc import Sequence

from src.domain.models import DigestEntry, Paper
from src.ranking.baseline import KeywordRanker
from src.ranking.interfaces import Ranker, RankingContext
from src.selection.interfaces import SelectionCriteria, SelectionResult


class BaselineSelectionEngine:
    def __init__(self, ranker: Ranker | None = None, exclude_ids: frozenset[str] = frozenset()):
        self._ranker = ranker or KeywordRanker()
        self._exclude = exclude_ids

    @property
    def strategy(self) -> str:
        return f"baseline/{self._ranker.name}-{self._ranker.version}"

    def select(self, candidates: Sequence[Paper], criteria: SelectionCriteria) -> SelectionResult:
        allowed = set(criteria.categories)
        filtered_out = {"already_sent": 0, "too_old": 0, "category": 0, "keyword": 0}

        kept: list[Paper] = []
        seen: set[str] = set()
        for paper in candidates:
            if paper.arxiv_id in self._exclude or paper.arxiv_id in seen:
                filtered_out["already_sent"] += 1
                continue
            if paper.published_at < criteria.published_since:
                filtered_out["too_old"] += 1
                continue
            if allowed and not allowed.intersection(paper.categories):
                filtered_out["category"] += 1
                continue
            seen.add(paper.arxiv_id)
            kept.append(paper)

        ranked = self._ranker.rank(
            kept, RankingContext(keywords=criteria.keywords, profile_text=criteria.profile_text)
        )
        if criteria.keywords and criteria.keyword_mode == "all":
            before = len(ranked)
            ranked = [s for s in ranked if s.matched_keywords]
            filtered_out["keyword"] = before - len(ranked)

        entries = [
            DigestEntry(
                paper=s.paper,
                position=i,
                score=s.score,
                matched_keywords=list(s.matched_keywords),
            )
            for i, s in enumerate(ranked[: criteria.max_papers], start=1)
        ]
        return SelectionResult(
            entries=entries,
            candidates_considered=len(candidates),
            strategy=self.strategy,
            filtered_out=filtered_out,
        )
