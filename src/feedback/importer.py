"""Manual feedback import from CSV (``arxiv_id,is_relevant,reason``).

* Blank rows and rows without a label are skipped (so the 20-line template can
  be filled progressively).
* arXiv ids are validated; the version suffix is ignored.
* Booleans accept true/false, 1/0, yes/no, sim/não (case-insensitive).
* Every row gets an ``import_hash`` (paper + label + reason + source); rows
  whose hash already exists in the database — or appears twice in the file —
  are skipped, so importing the same file twice is harmless. Changing a label
  or reason creates a *new* feedback row: history is preserved.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from src.core.exceptions import FeedbackImportError
from src.domain.models import Feedback, FeedbackSource, Paper, parse_arxiv_id
from src.domain.ports import FeedbackRepository, PaperRepository

REQUIRED_COLUMNS = ("arxiv_id", "is_relevant", "reason")
TRUE_VALUES = {"true", "1", "yes", "y", "sim", "s", "t", "relevant", "relevante"}
FALSE_VALUES = {"false", "0", "no", "n", "nao", "não", "f", "irrelevant", "irrelevante"}


@dataclass
class RowIssue:
    line: int
    arxiv_id: str
    problem: str


@dataclass
class ImportReport:
    total_rows: int = 0
    blank: int = 0
    unlabeled: int = 0
    invalid: list[RowIssue] = field(default_factory=list)
    not_found: list[RowIssue] = field(default_factory=list)
    duplicates_in_file: int = 0
    already_imported: int = 0
    imported: int = 0
    fetched_from_arxiv: int = 0
    dry_run: bool = False

    def lines(self) -> list[str]:
        out = [
            f"Rows read:                 {self.total_rows}",
            f"Blank rows:                {self.blank}",
            f"Unlabeled (skipped):       {self.unlabeled}",
            f"Invalid:                   {len(self.invalid)}",
            f"Paper not found:           {len(self.not_found)}",
            f"Duplicated in file:        {self.duplicates_in_file}",
            f"Already imported:          {self.already_imported}",
            f"{('Would import:' if self.dry_run else 'Imported:'):<27}{self.imported}",
        ]
        if self.fetched_from_arxiv:
            out.append(f"Fetched from arXiv:        {self.fetched_from_arxiv}")
        for issue in self.invalid + self.not_found:
            out.append(f"  line {issue.line}: {issue.arxiv_id or '<empty>'} — {issue.problem}")
        return out


def parse_bool(value: str) -> bool | None:
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValueError(f"invalid boolean: {value!r}")


def feedback_hash(arxiv_id: str, is_relevant: bool, reason: str | None, source: str) -> str:
    key = f"{arxiv_id}|{int(is_relevant)}|{(reason or '').strip()}|{source}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


@dataclass
class _ParsedRow:
    line: int
    arxiv_id: str
    is_relevant: bool
    reason: str | None
    import_hash: str


def _read_rows(text: str, report: ImportReport) -> list[_ParsedRow]:
    reader = csv.DictReader(io.StringIO(text))
    header = [h.strip().lower() for h in (reader.fieldnames or [])]
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        raise FeedbackImportError(f"CSV is missing required column(s): {missing}")
    reader.fieldnames = header

    parsed: list[_ParsedRow] = []
    seen: set[str] = set()
    for line, row in enumerate(reader, start=2):
        report.total_rows += 1
        raw_id = (row.get("arxiv_id") or "").strip()
        raw_label = (row.get("is_relevant") or "").strip()
        reason = (row.get("reason") or "").strip() or None
        if not raw_id and not raw_label and not reason:
            report.blank += 1
            continue
        try:
            arxiv_id, _ = parse_arxiv_id(raw_id)
        except ValueError:
            report.invalid.append(RowIssue(line, raw_id, "invalid arXiv id"))
            continue
        if not raw_label:
            report.unlabeled += 1
            continue
        try:
            label = parse_bool(raw_label)
        except ValueError as exc:
            report.invalid.append(RowIssue(line, raw_id, str(exc)))
            continue
        assert label is not None
        digest = feedback_hash(arxiv_id, label, reason, FeedbackSource.MANUAL.value)
        if digest in seen:
            report.duplicates_in_file += 1
            continue
        seen.add(digest)
        parsed.append(_ParsedRow(line, arxiv_id, label, reason, digest))
    return parsed


def import_feedback(
    csv_path: Path,
    *,
    papers: PaperRepository,
    feedback: FeedbackRepository,
    dry_run: bool = False,
    fetch_missing: Callable[[Sequence[str]], int] | None = None,
) -> ImportReport:
    """Import a feedback CSV. ``fetch_missing`` (optional) collects unknown ids from arXiv."""
    if not csv_path.is_file():
        raise FeedbackImportError(f"file not found: {csv_path}")
    report = ImportReport(dry_run=dry_run)
    rows = _read_rows(csv_path.read_text(encoding="utf-8-sig"), report)
    if not rows:
        return report

    ids = sorted({r.arxiv_id for r in rows})
    known: dict[str, Paper] = papers.get_by_arxiv_ids(ids)
    missing = [i for i in ids if i not in known]
    if missing and fetch_missing is not None and not dry_run:
        report.fetched_from_arxiv = fetch_missing(missing)
        known.update(papers.get_by_arxiv_ids(missing))

    existing = feedback.existing_hashes([r.import_hash for r in rows])
    to_insert: list[Feedback] = []
    for row in rows:
        paper = known.get(row.arxiv_id)
        if paper is None or paper.id is None:
            report.not_found.append(RowIssue(row.line, row.arxiv_id, "paper not in database"))
            continue
        if row.import_hash in existing:
            report.already_imported += 1
            continue
        to_insert.append(
            Feedback(
                paper_id=paper.id,
                is_relevant=row.is_relevant,
                reason=row.reason,
                source=FeedbackSource.MANUAL,
                import_hash=row.import_hash,
            )
        )

    if dry_run:
        report.imported = len(to_insert)
    elif to_insert:
        report.imported = feedback.insert_many(to_insert)
    return report


def write_labeling_template(path: Path, arxiv_ids: Sequence[str], rows: int = 20) -> Path:
    """Write a labeling CSV pre-filled with arxiv ids (labels left blank). Never overwrites."""
    if path.exists():
        raise FeedbackImportError(f"refusing to overwrite existing file: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(REQUIRED_COLUMNS)
        for arxiv_id in arxiv_ids:
            writer.writerow([arxiv_id, "", ""])
        for _ in range(max(0, rows - len(arxiv_ids))):
            writer.writerow(["", "", ""])
    return path
