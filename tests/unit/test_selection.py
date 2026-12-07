"""Selection engine and keyword ranker."""

from __future__ import annotations

from datetime import UTC, datetime

from src.ranking.baseline import KeywordRanker, match_keywords
from src.ranking.interfaces import RankingContext
from src.selection.baseline import BaselineSelectionEngine
from src.selection.interfaces import SelectionCriteria
from tests.conftest import make_paper

SINCE = datetime(2026, 11, 30, tzinfo=UTC)


def criteria(**kw) -> SelectionCriteria:
    base = dict(categories=("cs.AI", "cs.CL"), published_since=SINCE, max_papers=10)
    base.update(kw)
    return SelectionCriteria(**base)


def day(d: int) -> datetime:
    return datetime(2026, 12, d, 10, tzinfo=UTC)


def test_category_filter():
    papers = [
        make_paper("2612.00001", categories=["cs.AI"]),
        make_paper("2612.00002", categories=["cs.CV"]),
        make_paper("2612.00003", categories=["cs.CV", "cs.CL"]),  # cross-listed
    ]
    result = BaselineSelectionEngine().select(papers, criteria())
    assert {e.paper.arxiv_id for e in result.entries} == {"2612.00001", "2612.00003"}
    assert result.filtered_out["category"] == 1


def test_keyword_filter_all_mode():
    papers = [
        make_paper("2612.00001", title="Agents that plan", abstract="Text."),
        make_paper("2612.00002", title="Graph theory", abstract="Nothing relevant here."),
        make_paper("2612.00003", title="Vision", abstract="A new benchmark for agents."),
    ]
    result = BaselineSelectionEngine().select(
        papers, criteria(keywords=("agent", "benchmark"), keyword_mode="all")
    )
    # both score 2.0 (title hit x2 vs two abstract hits): tie broken by arxiv_id
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00001", "2612.00003"]
    assert result.entries[1].matched_keywords == ["agent", "benchmark"]
    assert result.filtered_out["keyword"] == 1


def test_keyword_boost_mode_keeps_non_matching_but_orders_matches_first():
    papers = [
        make_paper("2612.00001", title="Graph theory", abstract="No match.", published_at=day(6)),
        make_paper("2612.00002", title="LLM agents", abstract="No match.", published_at=day(1)),
    ]
    result = BaselineSelectionEngine().select(papers, criteria(keywords=("agent",)))
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00002", "2612.00001"]
    assert result.entries[0].score == 2.0 and result.entries[1].score == 0.0


def test_max_papers_limit_and_positions():
    papers = [make_paper(f"2612.{i:05d}", published_at=day(1 + i % 6)) for i in range(1, 30)]
    result = BaselineSelectionEngine().select(papers, criteria(max_papers=5))
    assert len(result.entries) == 5
    assert [e.position for e in result.entries] == [1, 2, 3, 4, 5]
    assert result.candidates_considered == 29


def test_publication_date_filter():
    papers = [
        make_paper("2612.00001", published_at=day(1)),
        make_paper("2611.00002", published_at=datetime(2026, 11, 1, tzinfo=UTC)),
    ]
    result = BaselineSelectionEngine().select(papers, criteria())
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00001"]
    assert result.filtered_out["too_old"] == 1


def test_already_sent_papers_are_excluded():
    papers = [make_paper("2612.00001"), make_paper("2612.00002")]
    engine = BaselineSelectionEngine(exclude_ids=frozenset({"2612.00001"}))
    result = engine.select(papers, criteria())
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00002"]
    assert result.filtered_out["already_sent"] == 1


def test_selection_is_deterministic():
    papers = [make_paper(f"2612.{i:05d}", published_at=day(3)) for i in range(1, 15)]
    c = criteria(keywords=("agent",), max_papers=7)
    a = BaselineSelectionEngine().select(papers, c)
    b = BaselineSelectionEngine().select(list(reversed(papers)), c)
    assert [e.paper.arxiv_id for e in a.entries] == [e.paper.arxiv_id for e in b.entries]


def test_ties_broken_by_recency_then_id():
    papers = [
        make_paper("2612.00002", published_at=day(3)),
        make_paper("2612.00001", published_at=day(3)),
        make_paper("2612.00009", published_at=day(5)),
    ]
    result = BaselineSelectionEngine().select(papers, criteria())
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00009", "2612.00001", "2612.00002"]


def test_strategy_identifier():
    assert BaselineSelectionEngine().strategy == "baseline/keyword-1"


def test_empty_candidates():
    result = BaselineSelectionEngine().select([], criteria())
    assert result.entries == [] and result.candidates_considered == 0


def test_custom_ranker_can_be_injected():
    class ReverseIdRanker:
        name, version = "reverse", "0"

        def rank(self, papers, context):
            from src.ranking.interfaces import ScoredPaper

            return [
                ScoredPaper(p, 1.0) for p in sorted(papers, key=lambda p: p.arxiv_id, reverse=True)
            ]

    papers = [make_paper("2612.00001"), make_paper("2612.00002")]
    engine = BaselineSelectionEngine(ranker=ReverseIdRanker())
    result = engine.select(papers, criteria())
    assert engine.strategy == "baseline/reverse-0"
    assert [e.paper.arxiv_id for e in result.entries] == ["2612.00002", "2612.00001"]


def test_keyword_matching_rules():
    text = "We evaluate LLMs and multi agent systems with retrieval-augmented generation."
    kws = ["LLM", "multi-agent", "retrieval augmented", "RAG", "agent"]
    assert match_keywords(text, kws) == ["LLM", "multi-agent", "retrieval augmented", "agent"]


def test_ranker_title_weighs_more_than_abstract():
    title_hit = make_paper("2612.00001", title="Agent planning", abstract="Nothing.")
    abstract_hit = make_paper("2612.00002", title="Planning", abstract="An agent plans.")
    ranked = KeywordRanker().rank([abstract_hit, title_hit], RankingContext(keywords=("agent",)))
    assert [s.paper.arxiv_id for s in ranked] == ["2612.00001", "2612.00002"]
    assert ranked[0].score == 2.0 and ranked[1].score == 1.0
