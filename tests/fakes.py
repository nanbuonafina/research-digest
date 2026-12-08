"""In-memory implementations of the ports, used by unit and workflow tests.

They enforce the same integrity rules as the SQL schema where it matters for
business logic (unique arxiv_id, one digest per date, FK existence,
unique feedback import_hash, one active profile per name).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from uuid import UUID

from src.collectors.arxiv_collector import FetchResult
from src.collectors.schemas import ArxivQuery, RawArxivEntry
from src.core.exceptions import CollectorError, EmailDeliveryError, RepositoryError
from src.domain.models import (
    CollectionRun,
    Delivery,
    DeliveryStatus,
    Digest,
    DigestStatus,
    Feedback,
    InterestProfile,
    Paper,
    RunStatus,
)
from src.notifications.interfaces import EmailMessage, SendResult


class MemoryPaperRepository:
    def __init__(self, store: MemoryStore):
        self.s = store

    def get_existing(self, arxiv_ids):
        return {
            a: (self.s.papers[a].id, self.s.papers[a].version, self.s.papers[a].updated_at)
            for a in arxiv_ids
            if a in self.s.papers
        }

    def upsert(self, papers):
        self.s.fail("papers.upsert")
        for p in papers:
            current = self.s.papers.get(p.arxiv_id)
            pid = current.id if current else uuid.uuid4()
            self.s.papers[p.arxiv_id] = p.model_copy(update={"id": pid})
        self.s.upsert_calls += 1

    def get_by_arxiv_ids(self, arxiv_ids):
        return {a: self.s.papers[a] for a in arxiv_ids if a in self.s.papers}

    def find_unsent_candidates(self, *, published_since, categories, limit):
        sent_ids = self.s.sent_paper_ids()
        cats = set(categories)
        out = [
            p
            for p in self.s.papers.values()
            if p.id not in sent_ids
            and p.published_at >= published_since
            and cats.intersection(p.categories)
        ]
        out.sort(key=lambda p: (-p.published_at.timestamp(), p.arxiv_id))
        return out[:limit]

    def count(self):
        return len(self.s.papers)


class MemoryRunRepository:
    def __init__(self, store: MemoryStore):
        self.s = store

    def start(self, run):
        self.s.fail("runs.start")
        run = run.model_copy(update={"id": uuid.uuid4()})
        self.s.runs[run.id] = run.model_copy(deep=True)
        return run

    def finish(self, run):
        if run.id not in self.s.runs:
            raise RepositoryError("unknown run")
        self.s.runs[run.id] = run.model_copy(deep=True)

    def last_successful(self):
        ok = [
            r
            for r in self.s.runs.values()
            if r.status is RunStatus.SUCCESS and r.mode == "incremental" and r.window_end
        ]
        return max(ok, key=lambda r: r.window_end) if ok else None

    def recent(self, limit=5):
        return sorted(self.s.runs.values(), key=lambda r: r.started_at, reverse=True)[:limit]


class MemoryDigestRepository:
    def __init__(self, store: MemoryStore):
        self.s = store

    def get_by_date(self, digest_date: date):
        d = self.s.digests.get(digest_date)
        return d.model_copy(deep=True) if d else None

    def create(self, digest: Digest):
        self.s.fail("digests.create")
        if digest.digest_date in self.s.digests:
            raise RepositoryError("duplicate key value violates unique constraint digest_date")
        known = {p.id for p in self.s.papers.values()}
        for e in digest.entries:
            if e.paper.id not in known:
                raise RepositoryError("violates foreign key constraint digest_papers_paper_id")
        created = digest.model_copy(update={"id": uuid.uuid4()}, deep=True)
        self.s.digests[digest.digest_date] = created
        return created.model_copy(deep=True)

    def _by_id(self, digest_id):
        for d in self.s.digests.values():
            if d.id == digest_id:
                return d
        raise RepositoryError("digest not found")

    def delete(self, digest_id):
        d = self._by_id(digest_id)
        del self.s.digests[d.digest_date]
        self.s.deliveries = [x for x in self.s.deliveries if x.digest_id != digest_id]

    def update_status(self, digest_id, status, *, sent_at=None, email_recipient=None):
        self.s.fail("digests.update_status")
        d = self._by_id(digest_id)
        if status is DigestStatus.SENT and (sent_at or d.sent_at) is None:
            raise RepositoryError("check constraint digest_history_sent_has_timestamp")
        d.status = status
        if sent_at is not None:
            d.sent_at = sent_at
        if email_recipient is not None:
            d.email_recipient = email_recipient

    def create_delivery(self, delivery: Delivery):
        delivery = delivery.model_copy(update={"id": uuid.uuid4()})
        self.s.deliveries.append(delivery)
        return delivery.model_copy()

    def update_delivery(self, delivery):
        if delivery.status is DeliveryStatus.SENT and not delivery.provider_message_id:
            raise RepositoryError("check constraint digest_deliveries_sent_has_id")
        for i, existing in enumerate(self.s.deliveries):
            if existing.id == delivery.id:
                self.s.deliveries[i] = delivery.model_copy()
                return
        raise RepositoryError("delivery not found")

    def deliveries(self, digest_id):
        return [d for d in self.s.deliveries if d.digest_id == digest_id]

    def recent(self, limit=5):
        return sorted(self.s.digests.values(), key=lambda d: d.digest_date, reverse=True)[:limit]


class MemoryFeedbackRepository:
    def __init__(self, store: MemoryStore):
        self.s = store

    def existing_hashes(self, hashes):
        return {f.import_hash for f in self.s.feedback if f.import_hash in set(hashes)}

    def insert_many(self, items: Sequence[Feedback]):
        known = {p.id for p in self.s.papers.values()}
        existing = {f.import_hash for f in self.s.feedback}
        for f in items:
            if f.paper_id not in known:
                raise RepositoryError("violates foreign key constraint paper_feedback_paper_id")
            if f.import_hash in existing:
                raise RepositoryError("duplicate key paper_feedback_import_hash_key")
            existing.add(f.import_hash)
            self.s.feedback.append(f.model_copy(update={"id": uuid.uuid4()}))
        return len(items)

    def count(self):
        return len(self.s.feedback)


class MemoryProfileRepository:
    def __init__(self, store: MemoryStore):
        self.s = store

    def get_active(self, name):
        return next((p for p in self.s.profiles if p.name == name and p.is_active), None)

    def latest_version(self, name):
        return max((p.version for p in self.s.profiles if p.name == name), default=0)

    def activate_new_version(self, profile: InterestProfile):
        for p in self.s.profiles:
            if p.name == profile.name:
                p.is_active = False
        stored = profile.model_copy(update={"id": uuid.uuid4(), "is_active": True})
        self.s.profiles.append(stored)
        return stored


@dataclass
class MemoryStore:
    papers: dict[str, Paper] = field(default_factory=dict)
    runs: dict[UUID, CollectionRun] = field(default_factory=dict)
    digests: dict[date, Digest] = field(default_factory=dict)
    deliveries: list[Delivery] = field(default_factory=list)
    feedback: list[Feedback] = field(default_factory=list)
    profiles: list[InterestProfile] = field(default_factory=list)
    failures: dict[str, Exception] = field(default_factory=dict)
    upsert_calls: int = 0

    def fail(self, op: str) -> None:
        if op in self.failures:
            raise self.failures[op]

    def sent_paper_ids(self) -> set[UUID]:
        return {
            e.paper.id
            for d in self.digests.values()
            if d.status is DigestStatus.SENT
            for e in d.entries
        }


class MemoryRepositories:
    def __init__(self, store: MemoryStore | None = None):
        self.store = store or MemoryStore()
        self.papers = MemoryPaperRepository(self.store)
        self.runs = MemoryRunRepository(self.store)
        self.digests = MemoryDigestRepository(self.store)
        self.feedback = MemoryFeedbackRepository(self.store)
        self.profiles = MemoryProfileRepository(self.store)
        self.ping_error: Exception | None = None

    def ping(self):
        if self.ping_error:
            raise self.ping_error


class FakeSource:
    """Stands in for ArxivClient (context manager + fetch)."""

    def __init__(
        self,
        entries: list[RawArxivEntry] | None = None,
        error: Exception | None = None,
        truncated: bool = False,
    ):
        self.entries = entries or []
        self.error = error
        self.truncated = truncated
        self.queries: list[ArxivQuery] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def fetch(self, query: ArxivQuery) -> FetchResult:
        self.queries.append(query)
        if self.error:
            raise self.error
        entries = self.entries
        if query.ids:
            entries = [e for e in entries if any(i in e.entry_id for i in query.ids)]
        return FetchResult(
            entries=list(entries),
            total_results=len(entries),
            pages_fetched=1,
            truncated=self.truncated,
        )


class FakeEmailProvider:
    name = "fake"

    def __init__(self, fail_times: int = 0, error: Exception | None = None):
        self.sent: list[EmailMessage] = []
        self.fail_times = fail_times
        self.error = error or EmailDeliveryError("provider down", retryable=True, status_code=503)
        self.calls = 0

    def send(self, message: EmailMessage) -> SendResult:
        self.calls += 1
        if self.calls <= self.fail_times:
            raise self.error
        self.sent.append(message)
        return SendResult(provider=self.name, message_id=f"msg-{len(self.sent)}")


def arxiv_unavailable() -> CollectorError:
    return CollectorError("arXiv API unavailable after 4 attempts: ConnectError")


class Clock:
    """Controllable clock for deterministic workflow tests."""

    def __init__(self, start: datetime):
        self.current = start

    def __call__(self) -> datetime:
        return self.current

    def advance(self, **kwargs) -> None:
        from datetime import timedelta

        self.current = self.current + timedelta(**kwargs)
