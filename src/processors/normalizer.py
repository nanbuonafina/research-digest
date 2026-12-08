"""Turn raw arXiv entries into validated ``Paper`` domain objects.

Normalization rules (deterministic, content-preserving):

* Unicode NFC; control characters removed.
* Whitespace collapsed (arXiv hard-wraps titles/abstracts with newlines) —
  the wording of the abstract is otherwise preserved verbatim.
* ``arxiv_id`` stored without version; the version is kept separately.
* Canonical, version-less ``https://arxiv.org/abs/<id>`` and ``/pdf/<id>`` URLs.
* Categories de-duplicated, primary category first.
* Datetimes parsed as timezone-aware UTC.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import ValidationError

from src.collectors.schemas import RawArxivEntry
from src.core.logging import get_logger
from src.domain.models import Author, Paper, parse_arxiv_id

log = get_logger(__name__)

_WS_RE = re.compile(r"\s+")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFC", value)
    value = _CONTROL_RE.sub("", value)
    return _WS_RE.sub(" ", value).strip()


def _optional(value: str | None) -> str | None:
    cleaned = clean_text(value)
    return cleaned or None


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _dedupe(items: Iterable[str]) -> list[str]:
    seen: dict[str, None] = {}
    for item in items:
        item = item.strip()
        if item and item not in seen:
            seen[item] = None
    return list(seen)


def normalize_entry(entry: RawArxivEntry, *, collected_at: datetime) -> Paper:
    """Normalize one entry. Raises ValueError / ValidationError when invalid."""
    base_id, version = parse_arxiv_id(entry.entry_id)
    primary = clean_text(entry.primary_category) or None
    categories = _dedupe([primary, *entry.categories] if primary else entry.categories)
    has_pdf = bool(entry.pdf_url)
    return Paper(
        arxiv_id=base_id,
        version=version or 1,
        title=clean_text(entry.title),
        abstract=clean_text(entry.summary),
        authors=[
            Author(name=clean_text(a.name), affiliation=_optional(a.affiliation))
            for a in entry.authors
            if clean_text(a.name)
        ],
        categories=categories,
        primary_category=primary,
        published_at=_parse_datetime(entry.published),
        updated_at=_parse_datetime(entry.updated or entry.published),
        paper_url=f"https://arxiv.org/abs/{base_id}",
        pdf_url=f"https://arxiv.org/pdf/{base_id}" if has_pdf else None,
        doi=_optional(entry.doi),
        journal_ref=_optional(entry.journal_ref),
        comment=_optional(entry.comment),
        collected_at=collected_at,
    )


@dataclass
class NormalizationResult:
    papers: list[Paper] = field(default_factory=list)
    invalid: int = 0


def normalize_entries(
    entries: Iterable[RawArxivEntry], *, collected_at: datetime
) -> NormalizationResult:
    result = NormalizationResult()
    for entry in entries:
        try:
            result.papers.append(normalize_entry(entry, collected_at=collected_at))
        except (ValueError, ValidationError) as exc:
            result.invalid += 1
            log.warning(
                "discarding invalid arXiv entry",
                extra={"entry_id": entry.entry_id, "error": str(exc).splitlines()[0]},
            )
    return result
