"""Persistence ports (repository contracts).

Business logic depends only on these protocols. ``src.database.repositories``
implements them on Supabase; the test-suite implements them in memory. A future
backend (e.g. plain PostgreSQL on Cloud SQL) only needs to satisfy the same
contracts.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from src.domain.models import (
    CollectionRun,
    Delivery,
    Digest,
    DigestStatus,
    Feedback,
    InterestProfile,
    Paper,
)


class PaperRepository(Protocol):
    def get_existing(self, arxiv_ids: Sequence[str]) -> dict[str, tuple[UUID, int, datetime]]:
        """Map arxiv_id -> (id, version, updated_at) for ids already stored."""
        ...

    def upsert(self, papers: Sequence[Paper]) -> None:
        """Insert or update papers keyed by arxiv_id (never touches feedback/history)."""
        ...

    def get_by_arxiv_ids(self, arxiv_ids: Sequence[str]) -> dict[str, Paper]: ...

    def find_unsent_candidates(
        self, *, published_since: datetime, categories: Sequence[str], limit: int
    ) -> list[Paper]:
        """Papers published since the date, in any of the categories, never sent in a digest."""
        ...

    def count(self) -> int: ...


class CollectionRunRepository(Protocol):
    def start(self, run: CollectionRun) -> CollectionRun: ...

    def finish(self, run: CollectionRun) -> None: ...

    def last_successful(self) -> CollectionRun | None: ...

    def recent(self, limit: int = 5) -> list[CollectionRun]: ...


class DigestRepository(Protocol):
    def get_by_date(self, digest_date: date) -> Digest | None:
        """Return the digest (with ordered entries) for a date, if any."""
        ...

    def create(self, digest: Digest) -> Digest:
        """Persist digest + digest_papers. Fails if a digest already exists for the date."""
        ...

    def delete(self, digest_id: UUID) -> None: ...

    def update_status(
        self,
        digest_id: UUID,
        status: DigestStatus,
        *,
        sent_at: datetime | None = None,
        email_recipient: str | None = None,
    ) -> None: ...

    def create_delivery(self, delivery: Delivery) -> Delivery: ...

    def update_delivery(self, delivery: Delivery) -> None: ...

    def deliveries(self, digest_id: UUID) -> list[Delivery]: ...

    def recent(self, limit: int = 5) -> list[Digest]: ...


class FeedbackRepository(Protocol):
    def existing_hashes(self, hashes: Sequence[str]) -> set[str]: ...

    def insert_many(self, items: Sequence[Feedback]) -> int: ...

    def count(self) -> int: ...


class ProfileRepository(Protocol):
    def get_active(self, name: str) -> InterestProfile | None: ...

    def latest_version(self, name: str) -> int: ...

    def activate_new_version(self, profile: InterestProfile) -> InterestProfile:
        """Insert a new version and make it the only active one for its name."""
        ...


class Repositories(Protocol):
    papers: PaperRepository
    runs: CollectionRunRepository
    digests: DigestRepository
    feedback: FeedbackRepository
    profiles: ProfileRepository

    def ping(self) -> None:
        """Raise RepositoryError if the database (and schema) is not reachable."""
        ...
