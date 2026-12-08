"""HTTP client for the official arXiv API (https://info.arxiv.org/help/api/).

Responsibilities: build queries, paginate, respect the rate limit (one request
every ``request_delay`` seconds, as arXiv asks for), retry transient failures
with exponential backoff, and yield parsed raw entries. It knows nothing about
the database or the ranking logic.

Incremental mode note: the API does not support a ``lastUpdatedDate`` range
filter (it is silently rewritten to ``submittedDate``). To catch both new
papers *and* new versions of older papers we therefore sort by
``lastUpdatedDate`` descending and stop paginating once entries are older than
the window start.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime

import httpx

from src.collectors.arxiv_parser import parse_feed
from src.collectors.schemas import ArxivQuery, FeedPage, QueryMode, RawArxivEntry
from src.core.exceptions import CollectorError
from src.core.logging import get_logger

log = get_logger(__name__)

USER_AGENT = "research-digest/1.0 (personal paper digest; arXiv API client)"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}


@dataclass
class FetchResult:
    entries: list[RawArxivEntry]
    total_results: int
    pages_fetched: int
    truncated: bool  # stopped because of max_total cap


def _arxiv_date(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%d%H%M")


def _quote_term(term: str) -> str:
    term = term.replace('"', "").strip()
    return f'"{term}"' if " " in term or "-" in term else term


def build_search_query(query: ArxivQuery) -> str:
    if not query.categories:
        raise ValueError("at least one category is required")
    parts = ["(" + " OR ".join(f"cat:{c}" for c in query.categories) + ")"]
    if query.keywords:
        terms = []
        for kw in query.keywords:
            q = _quote_term(kw)
            terms.extend([f"ti:{q}", f"abs:{q}"])
        parts.append("(" + " OR ".join(terms) + ")")
    if query.mode is QueryMode.HISTORICAL:
        if not (query.window_start and query.window_end):
            raise ValueError("historical mode requires window_start and window_end")
        parts.append(
            f"submittedDate:[{_arxiv_date(query.window_start)} TO {_arxiv_date(query.window_end)}]"
        )
    return " AND ".join(parts)


def _parse_dt(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


class ArxivClient:
    def __init__(
        self,
        *,
        base_url: str,
        page_size: int = 100,
        max_total: int = 5000,
        max_retries: int = 3,
        request_delay: float = 3.0,
        timeout: float = 60.0,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.base_url = base_url
        self.page_size = page_size
        self.max_total = max_total
        self.max_retries = max_retries
        self.request_delay = request_delay
        self._http = http_client or httpx.Client(
            timeout=timeout, headers={"User-Agent": USER_AGENT}, follow_redirects=True
        )
        self._owns_http = http_client is None
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None
        self.last_truncated = False

    def close(self) -> None:
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> ArxivClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- low level ------------------------------------------------------------

    def _throttle(self) -> None:
        if self._last_request is None:
            return
        wait = self.request_delay - (self._clock() - self._last_request)
        if wait > 0:
            self._sleep(wait)

    def _get(self, params: dict[str, str | int]) -> str:
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            self._throttle()
            self._last_request = self._clock()
            try:
                response = self._http.get(self.base_url, params=params)
            except httpx.TransportError as exc:  # connection, timeout, DNS...
                last_error = exc
                log.warning(
                    "arXiv request failed",
                    extra={"attempt": attempt + 1, "error": type(exc).__name__},
                )
            else:
                if response.status_code == 200:
                    return response.text
                if response.status_code not in RETRYABLE_STATUS:
                    raise CollectorError(
                        f"arXiv API returned HTTP {response.status_code}: {response.text[:200]}"
                    )
                last_error = CollectorError(f"arXiv API returned HTTP {response.status_code}")
                log.warning(
                    "arXiv request returned retryable status",
                    extra={"attempt": attempt + 1, "status": response.status_code},
                )
                retry_after = response.headers.get("Retry-After")
                if retry_after and retry_after.isdigit() and attempt < self.max_retries:
                    self._sleep(min(float(retry_after), 300.0))
                    continue
            if attempt < self.max_retries:
                self._sleep(max(self.request_delay, 1.0) * (2**attempt))
        raise CollectorError(
            f"arXiv API unavailable after {self.max_retries + 1} attempts: {last_error}"
        ) from last_error

    def fetch_page(self, query: ArxivQuery, start: int, size: int) -> FeedPage:
        params: dict[str, str | int] = {"start": start, "max_results": size}
        if query.mode is QueryMode.IDS:
            params["id_list"] = ",".join(query.ids)
        else:
            params["search_query"] = build_search_query(query)
            if query.mode is QueryMode.HISTORICAL:
                params["sortBy"] = "submittedDate"
            else:
                params["sortBy"] = "lastUpdatedDate"
            params["sortOrder"] = "descending"
        return parse_feed(self._get(params))

    # -- high level -----------------------------------------------------------

    def iter_pages(self, query: ArxivQuery) -> Iterator[FeedPage]:
        """Yield pages until the result set (or the incremental window) is exhausted."""
        self.last_truncated = False
        start = 0
        fetched = 0
        empty_retries = 0
        size = self.page_size
        if query.mode is QueryMode.IDS:
            size = max(len(query.ids), 1)

        while fetched < self.max_total:
            page_size = min(size, self.max_total - fetched)
            page = self.fetch_page(query, start, page_size)

            if not page.entries:
                # arXiv occasionally returns an empty page mid-pagination.
                if start < page.total_results and empty_retries < self.max_retries:
                    empty_retries += 1
                    log.warning(
                        "arXiv returned an empty page before the end; retrying",
                        extra={"start": start, "total_results": page.total_results},
                    )
                    self._sleep(max(self.request_delay, 1.0) * (2 ** (empty_retries - 1)))
                    continue
                if start < page.total_results:
                    raise CollectorError(
                        f"arXiv kept returning empty pages at start={start} "
                        f"(total_results={page.total_results})"
                    )
                yield page
                return

            empty_retries = 0
            fetched += len(page.entries)
            yield page

            if query.mode is QueryMode.IDS:
                return
            if start + len(page.entries) >= page.total_results:
                return
            if query.mode is QueryMode.INCREMENTAL and query.window_start is not None:
                oldest = _parse_dt(page.entries[-1].updated)
                if oldest is not None and oldest < query.window_start:
                    return
            start += len(page.entries)
        # Loop exited only because the safety cap was reached.
        self.last_truncated = True

    def fetch(self, query: ArxivQuery) -> FetchResult:
        entries: list[RawArxivEntry] = []
        pages = 0
        total = 0
        for page in self.iter_pages(query):
            pages += 1
            total = page.total_results
            entries.extend(page.entries)
            log.info(
                "arXiv page fetched",
                extra={"page": pages, "entries": len(page.entries), "total_results": total},
            )

        if query.mode is QueryMode.INCREMENTAL and query.window_start is not None:
            in_window = []
            for entry in entries:
                updated = _parse_dt(entry.updated)
                if updated is None or updated >= query.window_start:
                    in_window.append(entry)
            entries = in_window

        truncated = self.last_truncated
        if truncated:
            log.warning(
                "arXiv fetch reached ARXIV_MAX_TOTAL_RESULTS cap; some papers may be missing",
                extra={"cap": self.max_total},
            )
        return FetchResult(
            entries=entries, total_results=total, pages_fetched=pages, truncated=truncated
        )
