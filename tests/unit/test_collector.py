"""arXiv client: query building, parsing, pagination, retries, rate limit."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx
import pytest
import respx

from src.collectors.arxiv_collector import ArxivClient, build_search_query
from src.collectors.arxiv_parser import parse_feed
from src.collectors.schemas import ArxivQuery, QueryMode
from src.core.exceptions import CollectorError, ParseError
from tests.fixtures.atom import ERROR_FEED, EntrySpec, feed_xml

URL = "https://export.arxiv.org/api/query"


class Sleeper:
    def __init__(self):
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def make_client(sleep=None, **kw) -> ArxivClient:
    defaults = dict(base_url=URL, page_size=2, max_total=100, max_retries=2, request_delay=3.0)
    defaults.update(kw)
    return ArxivClient(
        http_client=httpx.Client(), sleep=sleep or Sleeper(), clock=lambda: 0.0, **defaults
    )


QUERY = ArxivQuery(categories=("cs.AI", "cs.LG"))


# -- query building ----------------------------------------------------------


def test_build_query_categories_and_keywords():
    q = build_search_query(
        ArxivQuery(categories=("cs.AI", "cs.CL"), keywords=("large language model", "RAG"))
    )
    assert q == (
        '(cat:cs.AI OR cat:cs.CL) AND (ti:"large language model" OR abs:"large language model" '
        "OR ti:RAG OR abs:RAG)"
    )


def test_build_query_historical_range():
    q = build_search_query(
        ArxivQuery(
            categories=("cs.AI",),
            mode=QueryMode.HISTORICAL,
            window_start=datetime(2026, 12, 1, tzinfo=UTC),
            window_end=datetime(2026, 12, 7, 23, 59, tzinfo=UTC),
        )
    )
    assert q == "(cat:cs.AI) AND submittedDate:[202612010000 TO 202612072359]"


def test_build_query_requires_categories():
    with pytest.raises(ValueError):
        build_search_query(ArxivQuery(categories=()))


# -- parsing -----------------------------------------------------------------


def test_parse_valid_feed_extracts_all_fields():
    page = parse_feed(
        feed_xml([EntrySpec(doi="10.1000/xyz", journal_ref="Proc. X 2026")], total=42)
    )
    assert page.total_results == 42
    (e,) = page.entries
    assert e.entry_id == "http://arxiv.org/abs/2612.01234v1"
    assert e.primary_category == "cs.CL"
    assert e.categories == ("cs.CL", "cs.AI", "cs.LG")
    assert e.authors[0].name == "Ana Souza" and e.authors[0].affiliation == "UFPE"
    assert e.pdf_url == "https://arxiv.org/pdf/2612.01234v1"
    assert e.doi == "10.1000/xyz"
    assert e.journal_ref == "Proc. X 2026"
    assert e.comment == "12 pages, 4 figures"


def test_parse_empty_feed():
    page = parse_feed(feed_xml([], total=0))
    assert page.entries == [] and page.total_results == 0


def test_parse_invalid_xml():
    with pytest.raises(ParseError):
        parse_feed("<html>maintenance</html")


def test_parse_api_error_entry():
    with pytest.raises(CollectorError, match="incorrect id format"):
        parse_feed(ERROR_FEED)


def test_parse_rejects_entity_expansion():
    evil = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><feed>&a;</feed>'
    with pytest.raises(ParseError):
        parse_feed(evil)


# -- HTTP behaviour ----------------------------------------------------------


@respx.mock
def test_fetch_valid_response():
    respx.get(URL).mock(return_value=httpx.Response(200, text=feed_xml([EntrySpec()])))
    result = make_client().fetch(QUERY)
    assert len(result.entries) == 1
    assert result.pages_fetched == 1 and not result.truncated


@respx.mock
def test_fetch_sends_expected_params():
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=feed_xml([])))
    make_client().fetch(QUERY)
    params = route.calls[0].request.url.params
    assert params["search_query"] == "(cat:cs.AI OR cat:cs.LG)"
    assert params["sortBy"] == "lastUpdatedDate" and params["sortOrder"] == "descending"
    assert params["start"] == "0" and params["max_results"] == "2"


@respx.mock
def test_fetch_empty_response():
    respx.get(URL).mock(return_value=httpx.Response(200, text=feed_xml([], total=0)))
    result = make_client().fetch(QUERY)
    assert result.entries == [] and result.pages_fetched == 1


@respx.mock
def test_pagination_walks_all_pages_with_rate_limit():
    pages = [
        feed_xml([EntrySpec(arxiv_id="2612.00001"), EntrySpec(arxiv_id="2612.00002")], total=5),
        feed_xml(
            [EntrySpec(arxiv_id="2612.00003"), EntrySpec(arxiv_id="2612.00004")], total=5, start=2
        ),
        feed_xml([EntrySpec(arxiv_id="2612.00005")], total=5, start=4),
    ]
    route = respx.get(URL).mock(side_effect=[httpx.Response(200, text=p) for p in pages])
    sleeper = Sleeper()
    result = make_client(sleep=sleeper).fetch(QUERY)
    assert [e.entry_id[-12:-2] for e in result.entries] == [
        "2612.00001",
        "2612.00002",
        "2612.00003",
        "2612.00004",
        "2612.00005",
    ]
    assert [c.request.url.params["start"] for c in route.calls] == ["0", "2", "4"]
    # clock is frozen at 0, so every request after the first waits the full delay
    assert sleeper.calls == [3.0, 3.0]


@respx.mock
def test_pagination_respects_max_total_cap():
    route = respx.get(URL).mock(
        return_value=httpx.Response(
            200,
            text=feed_xml(
                [EntrySpec(arxiv_id="2612.00001"), EntrySpec(arxiv_id="2612.00002")], total=1000
            ),
        )
    )
    result = make_client(max_total=4).fetch(QUERY)
    assert route.call_count == 2
    assert result.truncated is True


@respx.mock
def test_incremental_mode_stops_at_window_start():
    window_start = datetime(2026, 12, 4, tzinfo=UTC)
    page1 = feed_xml(
        [
            EntrySpec(arxiv_id="2612.00001", published="2026-12-05T10:00:00Z"),
            EntrySpec(arxiv_id="2612.00002", published="2026-12-03T10:00:00Z"),
        ],
        total=500,
    )
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=page1))
    q = ArxivQuery(categories=("cs.AI",), window_start=window_start)
    result = make_client().fetch(q)
    assert route.call_count == 1  # did not paginate past the window
    assert [e.entry_id for e in result.entries] == ["http://arxiv.org/abs/2612.00001v1"]


@respx.mock
def test_incremental_mode_keeps_updated_versions_of_old_papers():
    """An old paper with a new version (updated inside the window) is collected."""
    window_start = datetime(2026, 12, 4, tzinfo=UTC)
    page = feed_xml(
        [
            EntrySpec(
                arxiv_id="2601.00042",
                version=3,
                published="2026-01-10T10:00:00Z",
                updated="2026-12-05T08:00:00Z",
            )
        ]
    )
    respx.get(URL).mock(return_value=httpx.Response(200, text=page))
    result = make_client().fetch(ArxivQuery(categories=("cs.AI",), window_start=window_start))
    assert len(result.entries) == 1


@respx.mock
def test_connection_failure_retries_with_exponential_backoff_then_fails():
    route = respx.get(URL).mock(side_effect=httpx.ConnectError("boom"))
    sleeper = Sleeper()
    with pytest.raises(CollectorError, match="unavailable after 3 attempts"):
        make_client(sleep=sleeper, max_retries=2).fetch(QUERY)
    assert route.call_count == 3
    backoffs = [s for s in sleeper.calls if s in (3.0, 6.0)]
    assert 6.0 in backoffs  # 3 * 2**1


@respx.mock
def test_transient_503_is_retried_and_recovers():
    respx.get(URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, text=feed_xml([EntrySpec()]))]
    )
    result = make_client().fetch(QUERY)
    assert len(result.entries) == 1


@respx.mock
def test_retry_after_header_is_honoured():
    respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(200, text=feed_xml([])),
        ]
    )
    sleeper = Sleeper()
    make_client(sleep=sleeper).fetch(QUERY)
    assert 7.0 in sleeper.calls


@respx.mock
def test_client_error_is_not_retried():
    route = respx.get(URL).mock(return_value=httpx.Response(400, text="bad query"))
    with pytest.raises(CollectorError, match="HTTP 400"):
        make_client().fetch(QUERY)
    assert route.call_count == 1


@respx.mock
def test_spurious_empty_page_mid_pagination_is_retried():
    good1 = feed_xml([EntrySpec(arxiv_id="2612.00001"), EntrySpec(arxiv_id="2612.00002")], total=3)
    empty = feed_xml([], total=3, start=2)
    good2 = feed_xml([EntrySpec(arxiv_id="2612.00003")], total=3, start=2)
    respx.get(URL).mock(side_effect=[httpx.Response(200, text=t) for t in (good1, empty, good2)])
    result = make_client().fetch(QUERY)
    assert len(result.entries) == 3


@respx.mock
def test_persistent_empty_pages_raise():
    good1 = feed_xml([EntrySpec(arxiv_id="2612.00001"), EntrySpec(arxiv_id="2612.00002")], total=9)
    empty = feed_xml([], total=9, start=2)
    respx.get(URL).mock(
        side_effect=[httpx.Response(200, text=good1)] + [httpx.Response(200, text=empty)] * 5
    )
    with pytest.raises(CollectorError, match="empty pages"):
        make_client(max_retries=2).fetch(QUERY)


@respx.mock
def test_id_list_mode():
    route = respx.get(URL).mock(return_value=httpx.Response(200, text=feed_xml([EntrySpec()])))
    make_client().fetch(
        ArxivQuery(categories=("cs.AI",), mode=QueryMode.IDS, ids=("2612.01234", "2612.04321"))
    )
    params = route.calls[0].request.url.params
    assert params["id_list"] == "2612.01234,2612.04321"
    assert "search_query" not in params
