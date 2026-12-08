"""Supabase implementation of CollectionRunRepository."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from supabase import Client

from src.database.repositories._base import parse_ts, run, ts
from src.domain.models import CollectionRun, CollectionStats, RunStatus


def _to_row(r: CollectionRun) -> dict[str, Any]:
    s = r.stats
    return {
        "run_id": r.run_id,
        "started_at": ts(r.started_at),
        "finished_at": ts(r.finished_at),
        "status": r.status.value,
        "trigger": r.trigger,
        "mode": r.mode,
        "window_start": ts(r.window_start),
        "window_end": ts(r.window_end),
        "categories": r.categories,
        "keywords": r.keywords,
        "papers_found": s.papers_found,
        "papers_inserted": s.papers_inserted,
        "papers_updated": s.papers_updated,
        "papers_unchanged": s.papers_unchanged,
        "duplicates_in_batch": s.duplicates_in_batch,
        "invalid_entries": s.invalid_entries,
        "pages_fetched": s.pages_fetched,
        "error_message": (r.error_message or None) and r.error_message[:2000],
    }


def _from_row(row: dict[str, Any]) -> CollectionRun:
    return CollectionRun(
        id=UUID(row["id"]),
        run_id=row.get("run_id"),
        started_at=parse_ts(row["started_at"]),
        finished_at=parse_ts(row.get("finished_at")),
        status=RunStatus(row["status"]),
        trigger=row.get("trigger") or "manual",
        mode=row.get("mode") or "incremental",
        window_start=parse_ts(row.get("window_start")),
        window_end=parse_ts(row.get("window_end")),
        categories=row.get("categories") or [],
        keywords=row.get("keywords") or [],
        stats=CollectionStats(
            papers_found=row.get("papers_found", 0),
            papers_inserted=row.get("papers_inserted", 0),
            papers_updated=row.get("papers_updated", 0),
            papers_unchanged=row.get("papers_unchanged", 0),
            duplicates_in_batch=row.get("duplicates_in_batch", 0),
            invalid_entries=row.get("invalid_entries", 0),
            pages_fetched=row.get("pages_fetched", 0),
        ),
        error_message=row.get("error_message"),
    )


class SupabaseCollectionRunRepository:
    table = "collection_runs"

    def __init__(self, client: Client):
        self._client = client

    def start(self, run_: CollectionRun) -> CollectionRun:
        response = run(
            "collection_runs.start",
            lambda: self._client.table(self.table).insert(_to_row(run_)).execute(),
        )
        return run_.model_copy(update={"id": UUID(response.data[0]["id"])})

    def finish(self, run_: CollectionRun) -> None:
        if run_.id is None:
            raise ValueError("cannot finish a run that was never started")
        run(
            "collection_runs.finish",
            lambda: (
                self._client.table(self.table)
                .update(_to_row(run_), returning="minimal")
                .eq("id", str(run_.id))
                .execute()
            ),
        )

    def last_successful(self) -> CollectionRun | None:
        response = run(
            "collection_runs.last_successful",
            lambda: (
                self._client.table(self.table)
                .select("*")
                .eq("status", RunStatus.SUCCESS.value)
                .eq("mode", "incremental")
                .not_.is_("window_end", "null")
                .order("window_end", desc=True)
                .limit(1)
                .execute()
            ),
        )
        return _from_row(response.data[0]) if response.data else None

    def recent(self, limit: int = 5) -> list[CollectionRun]:
        response = run(
            "collection_runs.recent",
            lambda: (
                self._client.table(self.table)
                .select("*")
                .order("started_at", desc=True)
                .limit(limit)
                .execute()
            ),
        )
        return [_from_row(r) for r in response.data]
