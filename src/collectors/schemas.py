"""Raw (pre-normalization) data structures produced by collectors."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


@dataclass(frozen=True)
class RawAuthor:
    name: str
    affiliation: str | None = None


@dataclass(frozen=True)
class RawArxivEntry:
    """One ``<entry>`` of the arXiv Atom feed, with values as found in the XML."""

    entry_id: str  # e.g. http://arxiv.org/abs/2401.01234v2
    title: str
    summary: str
    published: str
    updated: str
    authors: tuple[RawAuthor, ...] = ()
    categories: tuple[str, ...] = ()
    primary_category: str | None = None
    abs_url: str | None = None
    pdf_url: str | None = None
    doi: str | None = None
    journal_ref: str | None = None
    comment: str | None = None


@dataclass(frozen=True)
class FeedPage:
    total_results: int
    start_index: int
    items_per_page: int
    entries: list[RawArxivEntry] = field(default_factory=list)


class QueryMode(StrEnum):
    INCREMENTAL = "incremental"  # newest updates first, stop at window_start
    HISTORICAL = "historical"  # submittedDate range
    IDS = "ids"  # explicit id_list


@dataclass(frozen=True)
class ArxivQuery:
    categories: tuple[str, ...]
    keywords: tuple[str, ...] = ()
    mode: QueryMode = QueryMode.INCREMENTAL
    window_start: datetime | None = None
    window_end: datetime | None = None
    ids: tuple[str, ...] = ()
