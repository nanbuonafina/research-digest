"""Supabase implementation of DigestRepository (digest_history, digest_papers,
digest_deliveries)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from supabase import Client

from src.core.exceptions import RepositoryError
from src.database.repositories._base import parse_ts, run, ts
from src.database.repositories.papers import row_to_paper
from src.domain.models import (
    Delivery,
    DeliveryStatus,
    Digest,
    DigestEntry,
    DigestStatus,
)


def _digest_from_row(row: dict[str, Any], entries: list[DigestEntry] | None = None) -> Digest:
    return Digest(
        id=UUID(row["id"]),
        digest_date=date.fromisoformat(row["digest_date"]),
        total_papers=row["total_papers"],
        selected_papers=row["selected_papers"],
        status=DigestStatus(row["status"]),
        selection_strategy=row.get("selection_strategy") or "baseline",
        email_recipient=row.get("email_recipient"),
        sent_at=parse_ts(row.get("sent_at")),
        markdown_path=row.get("markdown_path"),
        created_at=parse_ts(row.get("created_at")),
        entries=entries or [],
    )


def _delivery_from_row(row: dict[str, Any]) -> Delivery:
    return Delivery(
        id=UUID(row["id"]),
        digest_id=UUID(row["digest_id"]),
        provider=row["provider"],
        recipient=row["recipient"],
        status=DeliveryStatus(row["status"]),
        provider_message_id=row.get("provider_message_id"),
        error_message=row.get("error_message"),
        attempted_at=parse_ts(row.get("attempted_at")),
        completed_at=parse_ts(row.get("completed_at")),
    )


class SupabaseDigestRepository:
    def __init__(self, client: Client):
        self._client = client

    def get_by_date(self, digest_date: date) -> Digest | None:
        response = run(
            "digest_history.get_by_date",
            lambda: (
                self._client.table("digest_history")
                .select("*")
                .eq("digest_date", digest_date.isoformat())
                .limit(1)
                .execute()
            ),
        )
        if not response.data:
            return None
        row = response.data[0]
        entries_resp = run(
            "digest_papers.list",
            lambda: (
                self._client.table("digest_papers")
                .select("position,score,matched_keywords,papers(*)")
                .eq("digest_id", row["id"])
                .order("position")
                .execute()
            ),
        )
        entries = [
            DigestEntry(
                paper=row_to_paper(e["papers"]),
                position=e["position"],
                score=e.get("score"),
                matched_keywords=e.get("matched_keywords") or [],
            )
            for e in entries_resp.data
        ]
        return _digest_from_row(row, entries)

    def create(self, digest: Digest) -> Digest:
        header = {
            "digest_date": digest.digest_date.isoformat(),
            "total_papers": digest.total_papers,
            "selected_papers": digest.selected_papers,
            "status": digest.status.value,
            "selection_strategy": digest.selection_strategy,
            "markdown_path": digest.markdown_path,
        }
        response = run(
            "digest_history.create",
            lambda: self._client.table("digest_history").insert(header).execute(),
        )
        digest_id = UUID(response.data[0]["id"])
        if digest.entries:
            missing = [e.paper.arxiv_id for e in digest.entries if e.paper.id is None]
            if missing:
                self.delete(digest_id)
                raise RepositoryError(f"digest entries without persisted paper id: {missing[:5]}")
            rows = [
                {
                    "digest_id": str(digest_id),
                    "paper_id": str(e.paper.id),
                    "position": e.position,
                    "score": e.score,
                    "matched_keywords": e.matched_keywords,
                }
                for e in digest.entries
            ]
            try:
                run(
                    "digest_papers.create",
                    lambda: (
                        self._client.table("digest_papers")
                        .insert(rows, returning="minimal")
                        .execute()
                    ),
                )
            except RepositoryError:
                # Keep the database consistent: no digest header without its papers.
                self.delete(digest_id)
                raise
        return digest.model_copy(
            update={"id": digest_id, "created_at": parse_ts(response.data[0].get("created_at"))}
        )

    def delete(self, digest_id: UUID) -> None:
        run(
            "digest_history.delete",
            lambda: (
                self._client.table("digest_history")
                .delete(returning="minimal")
                .eq("id", str(digest_id))
                .execute()
            ),
        )

    def update_status(
        self,
        digest_id: UUID,
        status: DigestStatus,
        *,
        sent_at: datetime | None = None,
        email_recipient: str | None = None,
    ) -> None:
        values: dict[str, Any] = {"status": status.value}
        if sent_at is not None:
            values["sent_at"] = ts(sent_at)
        if email_recipient is not None:
            values["email_recipient"] = email_recipient
        run(
            "digest_history.update_status",
            lambda: (
                self._client.table("digest_history")
                .update(values, returning="minimal")
                .eq("id", str(digest_id))
                .execute()
            ),
        )

    def create_delivery(self, delivery: Delivery) -> Delivery:
        row = {
            "digest_id": str(delivery.digest_id),
            "provider": delivery.provider,
            "recipient": delivery.recipient,
            "status": delivery.status.value,
            "attempted_at": ts(delivery.attempted_at),
        }
        response = run(
            "digest_deliveries.create",
            lambda: self._client.table("digest_deliveries").insert(row).execute(),
        )
        return delivery.model_copy(update={"id": UUID(response.data[0]["id"])})

    def update_delivery(self, delivery: Delivery) -> None:
        if delivery.id is None:
            raise ValueError("delivery has no id")
        values = {
            "status": delivery.status.value,
            "provider_message_id": delivery.provider_message_id,
            "error_message": (delivery.error_message or None) and delivery.error_message[:2000],
            "completed_at": ts(delivery.completed_at),
        }
        run(
            "digest_deliveries.update",
            lambda: (
                self._client.table("digest_deliveries")
                .update(values, returning="minimal")
                .eq("id", str(delivery.id))
                .execute()
            ),
        )

    def deliveries(self, digest_id: UUID) -> list[Delivery]:
        response = run(
            "digest_deliveries.list",
            lambda: (
                self._client.table("digest_deliveries")
                .select("*")
                .eq("digest_id", str(digest_id))
                .order("attempted_at")
                .execute()
            ),
        )
        return [_delivery_from_row(r) for r in response.data]

    def recent(self, limit: int = 5) -> list[Digest]:
        response = run(
            "digest_history.recent",
            lambda: (
                self._client.table("digest_history")
                .select("*")
                .order("digest_date", desc=True)
                .limit(limit)
                .execute()
            ),
        )
        return [_digest_from_row(r) for r in response.data]
