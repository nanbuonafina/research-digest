"""Deduplication of normalized papers.

Two levels:

1. **In-batch** — the same paper can appear more than once in one collection
   (cross-listed categories, pagination shifts while arXiv updates). Keep the
   most recent version.
2. **Against the database** — classify each paper as *new*, *updated* (a newer
   arXiv version or a later ``updated_at``) or *unchanged* (skip the write).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from src.domain.models import Paper


def _is_newer(candidate: Paper, current: Paper) -> bool:
    return (candidate.version, candidate.updated_at) > (current.version, current.updated_at)


def dedupe_batch(papers: Iterable[Paper]) -> tuple[list[Paper], int]:
    """Return unique papers (latest version wins, first-seen order) and the duplicate count."""
    best: dict[str, Paper] = {}
    duplicates = 0
    for paper in papers:
        current = best.get(paper.arxiv_id)
        if current is None:
            best[paper.arxiv_id] = paper
            continue
        duplicates += 1
        if _is_newer(paper, current):
            best[paper.arxiv_id] = paper
    return list(best.values()), duplicates


@dataclass
class ChangeSet:
    new: list[Paper] = field(default_factory=list)
    updated: list[Paper] = field(default_factory=list)
    unchanged: list[Paper] = field(default_factory=list)

    @property
    def to_write(self) -> list[Paper]:
        return self.new + self.updated


def classify_against_existing(
    papers: Iterable[Paper], existing: Mapping[str, tuple[UUID, int, datetime]]
) -> ChangeSet:
    changes = ChangeSet()
    for paper in papers:
        stored = existing.get(paper.arxiv_id)
        if stored is None:
            changes.new.append(paper)
            continue
        _, stored_version, stored_updated = stored
        if (paper.version, paper.updated_at) > (stored_version, stored_updated):
            changes.updated.append(paper)
        else:
            changes.unchanged.append(paper)
    return changes
