"""Deterministic keyword ranker (V1 baseline — no ML).

score = 2 x (distinct keywords found in the title) + 1 x (distinct keywords found
in the abstract only). Ties are broken by publication date (newest first) and
then arxiv_id, so the same input always produces the same order.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache

from src.domain.models import Paper
from src.ranking.interfaces import RankingContext, ScoredPaper

TITLE_WEIGHT = 2.0
ABSTRACT_WEIGHT = 1.0


@lru_cache(maxsize=512)
def keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Case-insensitive whole-word match, tolerating simple plurals (LLM -> LLMs)."""
    escaped = re.escape(keyword.strip()).replace(r"\-", r"[\s\-]?").replace(r"\ ", r"[\s\-]+")
    return re.compile(rf"(?<![\w]){escaped}(?:s|es)?(?![\w])", re.IGNORECASE)


def match_keywords(text: str, keywords: Sequence[str]) -> list[str]:
    return [kw for kw in keywords if kw.strip() and keyword_pattern(kw).search(text)]


class KeywordRanker:
    name = "keyword"
    version = "1"

    def rank(self, papers: Sequence[Paper], context: RankingContext) -> list[ScoredPaper]:
        scored: list[ScoredPaper] = []
        for paper in papers:
            in_title = match_keywords(paper.title, context.keywords)
            in_abstract = [
                kw for kw in match_keywords(paper.abstract, context.keywords) if kw not in in_title
            ]
            score = TITLE_WEIGHT * len(in_title) + ABSTRACT_WEIGHT * len(in_abstract)
            scored.append(
                ScoredPaper(
                    paper=paper, score=score, matched_keywords=tuple(in_title + in_abstract)
                )
            )
        scored.sort(key=lambda s: (-s.score, -s.paper.published_at.timestamp(), s.paper.arxiv_id))
        return scored
