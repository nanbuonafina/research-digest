"""Supabase implementation of PaperRepository."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from supabase import Client

from src.database.repositories._base import (
    ID_CHUNK,
    PAGE_SIZE,
    WRITE_CHUNK,
    chunks,
    parse_ts,
    run,
    ts,
)
from src.domain.models import Author, Paper


def paper_to_row(paper: Paper) -> dict[str, Any]:
    """Row written by the collector. Excludes id/created_at so an upsert never
    changes a row's identity: feedback and digest history reference papers.id."""
    return {
        "arxiv_id": paper.arxiv_id,
        "version": paper.version,
        "title": paper.title,
        "abstract": paper.abstract,
        "authors": [a.model_dump(exclude_none=True) for a in paper.authors],
        "categories": paper.categories,
        "primary_category": paper.primary_category,
        "published_at": ts(paper.published_at),
        "updated_at": ts(paper.updated_at),
        "paper_url": paper.paper_url,
        "pdf_url": paper.pdf_url,
        "doi": paper.doi,
        "journal_ref": paper.journal_ref,
        "comment": paper.comment,
        "collected_at": ts(paper.collected_at or datetime.now(UTC)),
    }


def row_to_paper(row: dict[str, Any]) -> Paper:
    return Paper(
        id=UUID(row["id"]) if row.get("id") else None,
        arxiv_id=row["arxiv_id"],
        version=row.get("version") or 1,
        title=row["title"],
        abstract=row["abstract"],
        authors=[Author(**a) for a in row.get("authors") or []],
        categories=row["categories"],
        primary_category=row.get("primary_category"),
        published_at=parse_ts(row["published_at"]),
        updated_at=parse_ts(row["updated_at"]),
        paper_url=row["paper_url"],
        pdf_url=row.get("pdf_url"),
        doi=row.get("doi"),
        journal_ref=row.get("journal_ref"),
        comment=row.get("comment"),
        collected_at=parse_ts(row.get("collected_at")),
    )


class SupabasePaperRepository:
    table = "papers"

    def __init__(self, client: Client):
        self._client = client

    def get_existing(self, arxiv_ids: Sequence[str]) -> dict[str, tuple[UUID, int, datetime]]:
        result: dict[str, tuple[UUID, int, datetime]] = {}
        unique_ids = sorted(set(arxiv_ids))
        for chunk in chunks(unique_ids, ID_CHUNK):
            response = run(
                "papers.get_existing",
                lambda c=chunk: (
                    self._client.table(self.table)
                    .select("id,arxiv_id,version,updated_at")
                    .in_("arxiv_id", list(c))
                    .execute()
                ),
            )
            for row in response.data:
                result[row["arxiv_id"]] = (
                    UUID(row["id"]),
                    row["version"],
                    parse_ts(row["updated_at"]),
                )
        return result

    def upsert(self, papers: Sequence[Paper]) -> None:
        rows = [paper_to_row(p) for p in papers]
        for chunk in chunks(rows, WRITE_CHUNK):
            run(
                "papers.upsert",
                lambda c=chunk: (
                    self._client.table(self.table)
                    .upsert(list(c), on_conflict="arxiv_id", returning="minimal")
                    .execute()
                ),
            )

    def get_by_arxiv_ids(self, arxiv_ids: Sequence[str]) -> dict[str, Paper]:
        result: dict[str, Paper] = {}
        for chunk in chunks(sorted(set(arxiv_ids)), ID_CHUNK):
            response = run(
                "papers.get_by_arxiv_ids",
                lambda c=chunk: (
                    self._client.table(self.table).select("*").in_("arxiv_id", list(c)).execute()
                ),
            )
            for row in response.data:
                result[row["arxiv_id"]] = row_to_paper(row)
        return result

    def find_unsent_candidates(
        self, *, published_since: datetime, categories: Sequence[str], limit: int
    ) -> list[Paper]:
        papers: list[Paper] = []
        offset = 0
        while len(papers) < limit:
            page = min(PAGE_SIZE, limit - len(papers))
            response = run(
                "papers.find_unsent_candidates",
                lambda o=offset, p=page: (
                    self._client.table("unsent_papers")
                    .select("*")
                    .gte("published_at", published_since.isoformat())
                    .overlaps("categories", list(categories))
                    .order("published_at", desc=True)
                    .order("arxiv_id")
                    .range(o, o + p - 1)
                    .execute()
                ),
            )
            papers.extend(row_to_paper(r) for r in response.data)
            if len(response.data) < page:
                break
            offset += page
        return papers

    def count(self) -> int:
        response = run(
            "papers.count",
            lambda: self._client.table(self.table).select("id", count="exact", head=True).execute(),
        )
        return response.count or 0
