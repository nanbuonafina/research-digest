"""Normalization, validation and deduplication."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from src.domain.models import Paper, parse_arxiv_id
from src.processors.deduplicator import classify_against_existing, dedupe_batch
from src.processors.normalizer import clean_text, normalize_entries, normalize_entry
from tests.conftest import entries, make_paper
from tests.fixtures.atom import EntrySpec

NOW = datetime(2026, 12, 7, 11, tzinfo=UTC)


def test_normalize_entry_fields():
    (raw,) = entries(EntrySpec(arxiv_id="2612.01234", version=2, updated="2026-12-05T08:00:00Z"))
    p = normalize_entry(raw, collected_at=NOW)
    assert p.arxiv_id == "2612.01234" and p.version == 2
    assert p.title == "Tool-Augmented Large Language Model Agents for Reproducible Benchmarking"
    assert p.abstract.startswith("We study how large language model agents use external tools")
    assert "\n" not in p.abstract and "  " not in p.abstract
    assert p.paper_url == "https://arxiv.org/abs/2612.01234"
    assert p.pdf_url == "https://arxiv.org/pdf/2612.01234"
    assert p.categories == ["cs.CL", "cs.AI", "cs.LG"] and p.primary_category == "cs.CL"
    assert p.published_at == datetime(2026, 12, 3, 17, 59, 59, tzinfo=UTC)
    assert p.updated_at == datetime(2026, 12, 5, 8, tzinfo=UTC)
    assert p.authors[0].affiliation == "UFPE" and p.authors[1].affiliation is None
    assert p.collected_at == NOW


def test_normalize_preserves_abstract_wording():
    summary = "Line one of the\nabstract with  $\\alpha$-terms\tand ünïcödé."
    (raw,) = entries(EntrySpec(summary=summary))
    p = normalize_entry(raw, collected_at=NOW)
    assert p.abstract == "Line one of the abstract with $\\alpha$-terms and ünïcödé."


def test_normalize_primary_category_first_and_deduplicated():
    (raw,) = entries(EntrySpec(categories=["cs.AI", "cs.RO", "cs.AI"], primary="cs.RO"))
    assert normalize_entry(raw, collected_at=NOW).categories == ["cs.RO", "cs.AI"]


def test_normalize_without_pdf_link():
    (raw,) = entries(EntrySpec(with_pdf=False))
    assert normalize_entry(raw, collected_at=NOW).pdf_url is None


def test_normalize_old_style_id():
    (raw,) = entries(EntrySpec(arxiv_id="cs/0112017", version=1))
    assert normalize_entry(raw, collected_at=NOW).arxiv_id == "cs/0112017"


def test_invalid_entries_are_counted_not_fatal():
    good, no_title, bad_date = entries(
        EntrySpec(arxiv_id="2612.00001"),
        EntrySpec(arxiv_id="2612.00002", title="   "),
        EntrySpec(arxiv_id="2612.00003", published="not-a-date"),
    )
    result = normalize_entries([good, no_title, bad_date], collected_at=NOW)
    assert [p.arxiv_id for p in result.papers] == ["2612.00001"]
    assert result.invalid == 2


def test_clean_text_removes_control_characters():
    assert clean_text("a\x00b\x07  c\n") == "ab c"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2612.01234", ("2612.01234", None)),
        ("2612.01234v3", ("2612.01234", 3)),
        ("http://arxiv.org/abs/2401.0001v2", ("2401.0001", 2)),
        ("https://arxiv.org/pdf/2401.00001.pdf", ("2401.00001", None)),
        ("arXiv:2401.00001", ("2401.00001", None)),
        ("hep-th/9901001v1", ("hep-th/9901001", 1)),
        ("math.GT/0309136", ("math.GT/0309136", None)),
    ],
)
def test_parse_arxiv_id(raw, expected):
    assert parse_arxiv_id(raw) == expected


@pytest.mark.parametrize("raw", ["", "12345", "2612.123", "abc", "2612.01234vX"])
def test_parse_arxiv_id_rejects_invalid(raw):
    with pytest.raises(ValueError):
        parse_arxiv_id(raw)


def test_paper_validation_rules():
    with pytest.raises(ValidationError):
        make_paper(arxiv_id="2612.01234v2")  # version must be separate
    with pytest.raises(ValidationError):
        make_paper(categories=[])
    with pytest.raises(ValidationError):
        make_paper(published_at=datetime(2026, 12, 4))  # naive datetime
    with pytest.raises(ValidationError):
        make_paper(title="")


# -- deduplication -----------------------------------------------------------


def test_dedupe_batch_keeps_latest_version_and_counts_duplicates():
    t = datetime(2026, 12, 4, tzinfo=UTC)
    v1 = make_paper("2612.00001", version=1, updated_at=t)
    v2 = make_paper("2612.00001", version=2, updated_at=t + timedelta(days=1))
    other = make_paper("2612.00002")
    unique, dups = dedupe_batch([v1, other, v2, v1])
    assert dups == 2
    assert [(p.arxiv_id, p.version) for p in unique] == [("2612.00001", 2), ("2612.00002", 1)]


def test_dedupe_same_paper_from_different_categories():
    a = make_paper("2612.00001", categories=["cs.AI"])
    b = make_paper("2612.00001", categories=["cs.AI"])
    unique, dups = dedupe_batch([a, b])
    assert len(unique) == 1 and dups == 1


def test_classify_against_existing():
    import uuid

    t = datetime(2026, 12, 4, tzinfo=UTC)
    existing = {
        "2612.00001": (uuid.uuid4(), 1, t),
        "2612.00002": (uuid.uuid4(), 1, t),
    }
    papers = [
        make_paper("2612.00001", version=1, updated_at=t),  # unchanged
        make_paper("2612.00002", version=2, updated_at=t + timedelta(days=1)),  # new version
        make_paper("2612.00003"),  # new
    ]
    changes = classify_against_existing(papers, existing)
    assert [p.arxiv_id for p in changes.new] == ["2612.00003"]
    assert [p.arxiv_id for p in changes.updated] == ["2612.00002"]
    assert [p.arxiv_id for p in changes.unchanged] == ["2612.00001"]
    assert {p.arxiv_id for p in changes.to_write} == {"2612.00002", "2612.00003"}


def test_older_version_never_overwrites_newer():
    import uuid

    t = datetime(2026, 12, 4, tzinfo=UTC)
    existing = {"2612.00001": (uuid.uuid4(), 3, t)}
    changes = classify_against_existing(
        [make_paper("2612.00001", version=2, updated_at=t)], existing
    )
    assert changes.to_write == []


def test_paper_model_roundtrip():
    p = make_paper()
    assert Paper.model_validate(p.model_dump()) == p
