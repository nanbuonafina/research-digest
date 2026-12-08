"""Feedback CSV import and interest-profile versioning."""

from __future__ import annotations

from pathlib import Path

import pytest

from src.core.exceptions import ConfigurationError, FeedbackImportError
from src.feedback.importer import import_feedback, parse_bool, write_labeling_template
from src.profiles.service import sync_profile
from tests.conftest import make_paper
from tests.fakes import MemoryRepositories

HEADER = "arxiv_id,is_relevant,reason\n"


@pytest.fixture
def repos_with_papers() -> MemoryRepositories:
    repos = MemoryRepositories()
    repos.papers.upsert(
        [make_paper("2612.00001"), make_paper("2612.00002"), make_paper("hep-th/9901001")]
    )
    return repos


def write(tmp_path: Path, content: str) -> Path:
    path = tmp_path / "labels.csv"
    path.write_text(content, encoding="utf-8")
    return path


def run(repos, path, **kw):
    return import_feedback(path, papers=repos.papers, feedback=repos.feedback, **kw)


def test_import_valid_rows_and_report(tmp_path, repos_with_papers):
    path = write(
        tmp_path,
        HEADER
        + "2612.00001,true,Practical agent benchmark\n"
        + '2612.00002v3,não,"Survey, no new insight"\n'
        + ",,\n"
        + "hep-th/9901001,1,\n",
    )
    report = run(repos_with_papers, path)
    assert report.imported == 3 and report.blank == 1 and not report.invalid
    stored = repos_with_papers.store.feedback
    assert [f.is_relevant for f in stored] == [True, False, True]
    assert stored[1].reason == "Survey, no new insight"  # reason preserved (with comma)
    assert all(f.source.value == "manual" for f in stored)


def test_reimport_is_idempotent(tmp_path, repos_with_papers):
    path = write(tmp_path, HEADER + "2612.00001,true,good\n")
    assert run(repos_with_papers, path).imported == 1
    report = run(repos_with_papers, path)
    assert report.imported == 0 and report.already_imported == 1
    assert repos_with_papers.feedback.count() == 1


def test_changed_label_creates_new_history_row(tmp_path, repos_with_papers):
    run(repos_with_papers, write(tmp_path, HEADER + "2612.00001,true,good\n"))
    report = run(repos_with_papers, write(tmp_path, HEADER + "2612.00001,false,changed mind\n"))
    assert report.imported == 1 and repos_with_papers.feedback.count() == 2


def test_duplicate_rows_in_same_file(tmp_path, repos_with_papers):
    path = write(tmp_path, HEADER + "2612.00001,yes,x\n2612.00001v2,true,x\n")
    report = run(repos_with_papers, path)
    assert report.imported == 1 and report.duplicates_in_file == 1


def test_invalid_ids_booleans_and_unknown_papers(tmp_path, repos_with_papers):
    path = write(
        tmp_path,
        HEADER
        + "not-an-id,true,x\n"
        + "2612.00001,maybe,x\n"
        + "2612.99999,true,x\n"
        + "2612.00002,,waiting\n",
    )
    report = run(repos_with_papers, path)
    assert report.imported == 0
    assert [(i.line, i.problem) for i in report.invalid] == [
        (2, "invalid arXiv id"),
        (3, "invalid boolean: 'maybe'"),
    ]
    assert [i.arxiv_id for i in report.not_found] == ["2612.99999"]
    assert report.unlabeled == 1
    text = "\n".join(report.lines())
    assert "line 2: not-an-id — invalid arXiv id" in text


def test_dry_run_does_not_write(tmp_path, repos_with_papers):
    report = run(repos_with_papers, write(tmp_path, HEADER + "2612.00001,true,x\n"), dry_run=True)
    assert report.imported == 1 and repos_with_papers.feedback.count() == 0
    assert "Would import:" in "\n".join(report.lines())


def test_fetch_missing_papers(tmp_path, repos_with_papers):
    def fetch(ids):
        repos_with_papers.papers.upsert([make_paper(i) for i in ids])
        return len(ids)

    report = run(
        repos_with_papers, write(tmp_path, HEADER + "2612.77777,true,x\n"), fetch_missing=fetch
    )
    assert report.fetched_from_arxiv == 1 and report.imported == 1


def test_missing_columns_and_file(tmp_path, repos_with_papers):
    with pytest.raises(FeedbackImportError, match="missing required column"):
        run(repos_with_papers, write(tmp_path, "id,label\n1,2\n"))
    with pytest.raises(FeedbackImportError, match="not found"):
        run(repos_with_papers, tmp_path / "nope.csv")


def test_utf8_bom_and_header_case(tmp_path, repos_with_papers):
    path = tmp_path / "bom.csv"
    path.write_text("﻿ArXiv_ID,Is_Relevant,Reason\n2612.00001,Sim,ok\n", encoding="utf-8")
    assert run(repos_with_papers, path).imported == 1


@pytest.mark.parametrize(
    ("value", "expected"), [("TRUE", True), ("0", False), ("Sim", True), ("nao", False)]
)
def test_parse_bool(value, expected):
    assert parse_bool(value) is expected


def test_repository_template_has_20_blank_rows():
    path = Path(__file__).resolve().parents[2] / "data" / "labeled_papers.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "arxiv_id,is_relevant,reason"
    assert len(lines) == 21 and all(line == ",," for line in lines[1:])


def test_write_labeling_template_never_overwrites(tmp_path):
    out = write_labeling_template(tmp_path / "t.csv", ["2612.00001"], rows=20)
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 21 and lines[1] == "2612.00001,,"
    with pytest.raises(FeedbackImportError):
        write_labeling_template(out, [])


# -- profile -------------------------------------------------------------------


def test_profile_versioning(tmp_path):
    repos = MemoryRepositories()
    path = tmp_path / "p.md"
    path.write_text("# Profile\n- AI\n", encoding="utf-8")
    first = sync_profile(repos.profiles, path)
    again = sync_profile(repos.profiles, path)
    assert first.created and first.profile.version == 1
    assert not again.created
    path.write_text("# Profile\n- AI\n- Agents\n", encoding="utf-8")
    second = sync_profile(repos.profiles, path)
    assert second.created and second.profile.version == 2
    active = [p for p in repos.store.profiles if p.is_active]
    assert len(active) == 1 and active[0].version == 2
    assert len(repos.store.profiles) == 2  # old version preserved


def test_profile_crlf_does_not_create_new_version(tmp_path):
    repos = MemoryRepositories()
    path = tmp_path / "p.md"
    path.write_bytes(b"# Profile\n- AI\n")
    sync_profile(repos.profiles, path)
    path.write_bytes(b"# Profile\r\n- AI\r\n")
    assert not sync_profile(repos.profiles, path).created


def test_missing_profile(tmp_path):
    with pytest.raises(ConfigurationError):
        sync_profile(MemoryRepositories().profiles, tmp_path / "missing.md")
