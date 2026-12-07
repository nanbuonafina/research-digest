"""Domain entities shared by every layer.

These models are persistence-agnostic: repositories translate them to and from
database rows, collectors produce them, the selection engine and digest
generator consume them.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

# New-style ids (0704.0001 onwards, 4 or 5 digit suffix) and old-style ids
# (e.g. hep-th/9901001, math.GT/0309136). Version suffix is optional.
ARXIV_ID_RE = re.compile(
    r"^(?:(?P<new>\d{4}\.\d{4,5})|(?P<old>[a-z\-]+(?:\.[A-Z]{2})?/\d{7}))(?:v(?P<version>\d+))?$"
)


def parse_arxiv_id(raw: str) -> tuple[str, int | None]:
    """Return ``(base_id, version)`` for an arXiv identifier or URL.

    Raises ValueError when the identifier is not a valid arXiv id.
    """
    value = raw.strip()
    value = re.sub(r"^https?://(export\.)?arxiv\.org/(abs|pdf)/", "", value)
    value = re.sub(r"^arxiv:", "", value, flags=re.IGNORECASE)
    value = value.removesuffix(".pdf")
    match = ARXIV_ID_RE.match(value)
    if not match:
        raise ValueError(f"invalid arXiv identifier: {raw!r}")
    base = match.group("new") or match.group("old")
    version = match.group("version")
    return base, int(version) if version else None


class Author(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    affiliation: str | None = None


class Paper(BaseModel):
    """A normalized arXiv paper (one row of ``papers``)."""

    model_config = ConfigDict(validate_assignment=True)

    id: UUID | None = None
    arxiv_id: str = Field(description="Base arXiv id, without version suffix")
    version: int = Field(default=1, ge=1)
    title: str = Field(min_length=1)
    abstract: str = Field(min_length=1)
    authors: list[Author] = Field(default_factory=list)
    categories: list[str] = Field(min_length=1)
    primary_category: str | None = None
    published_at: datetime
    updated_at: datetime
    paper_url: str
    pdf_url: str | None = None
    doi: str | None = None
    journal_ref: str | None = None
    comment: str | None = None
    collected_at: datetime | None = None

    @field_validator("arxiv_id")
    @classmethod
    def _valid_id(cls, value: str) -> str:
        base, version = parse_arxiv_id(value)
        if version is not None:
            raise ValueError("arxiv_id must not include a version suffix")
        return base

    @field_validator("published_at", "updated_at", "collected_at")
    @classmethod
    def _aware(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.tzinfo is None:
            raise ValueError("datetimes must be timezone-aware")
        return value

    @property
    def author_names(self) -> list[str]:
        return [a.name for a in self.authors]


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCESS = "success"
    PARTIAL = "partial"
    FAILED = "failed"


class CollectionStats(BaseModel):
    papers_found: int = 0
    papers_inserted: int = 0
    papers_updated: int = 0
    papers_unchanged: int = 0
    duplicates_in_batch: int = 0
    invalid_entries: int = 0
    pages_fetched: int = 0


class CollectionRun(BaseModel):
    id: UUID | None = None
    started_at: datetime
    finished_at: datetime | None = None
    status: RunStatus = RunStatus.RUNNING
    trigger: str = "manual"
    mode: str = "incremental"
    window_start: datetime | None = None
    window_end: datetime | None = None
    categories: list[str] = Field(default_factory=list)
    keywords: list[str] = Field(default_factory=list)
    stats: CollectionStats = Field(default_factory=CollectionStats)
    error_message: str | None = None
    run_id: str | None = None


class DigestStatus(StrEnum):
    GENERATED = "generated"  # produced, not yet delivered
    SENDING = "sending"  # delivery in progress (provider not yet confirmed)
    SENT = "sent"  # provider confirmed acceptance
    FAILED = "failed"  # last delivery attempt failed; can be resent
    EMPTY = "empty"  # nothing selected and DIGEST_SEND_EMPTY=false


class DigestEntry(BaseModel):
    paper: Paper
    position: int = Field(ge=1)
    score: float | None = None
    matched_keywords: list[str] = Field(default_factory=list)


class Digest(BaseModel):
    id: UUID | None = None
    digest_date: date
    total_papers: int = 0  # eligible candidates considered
    selected_papers: int = 0
    status: DigestStatus = DigestStatus.GENERATED
    selection_strategy: str = "baseline"
    email_recipient: str | None = None
    sent_at: datetime | None = None
    markdown_path: str | None = None
    created_at: datetime | None = None
    entries: list[DigestEntry] = Field(default_factory=list)


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class Delivery(BaseModel):
    id: UUID | None = None
    digest_id: UUID
    provider: str
    recipient: str
    status: DeliveryStatus = DeliveryStatus.PENDING
    provider_message_id: str | None = None
    error_message: str | None = None
    attempted_at: datetime | None = None
    completed_at: datetime | None = None


class FeedbackSource(StrEnum):
    MANUAL = "manual"
    AUTOMATED = "automated"


class Feedback(BaseModel):
    id: UUID | None = None
    paper_id: UUID
    is_relevant: bool
    reason: str | None = None
    source: FeedbackSource = FeedbackSource.MANUAL
    import_hash: str | None = None
    created_at: datetime | None = None


class InterestProfile(BaseModel):
    id: UUID | None = None
    name: str
    content: str
    content_hash: str
    version: int = 1
    is_active: bool = True
    created_at: datetime | None = None
