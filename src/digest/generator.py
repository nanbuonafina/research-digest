"""Digest rendering (Markdown + responsive HTML e-mail) and local archiving.

The generator is pure presentation: it receives a ``Digest`` (entries already
selected and ordered) and produces text. It does not know how papers were
selected, so swapping the selection engine for an ML model never touches it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from src.digest.summarizer import DEFAULT_MAX_CHARS, condense
from src.domain.models import Digest

TEMPLATES_DIR = Path(__file__).parent / "templates"
MAX_AUTHORS_SHOWN = 6

WEEKDAYS_PT = [
    "segunda-feira",
    "terça-feira",
    "quarta-feira",
    "quinta-feira",
    "sexta-feira",
    "sábado",
    "domingo",
]
MONTHS_PT = [
    "janeiro",
    "fevereiro",
    "março",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
]


@dataclass(frozen=True)
class RenderedDigest:
    subject: str
    markdown: str
    html: str
    text: str


def _format_authors(names: list[str]) -> str:
    if not names:
        return "Autores não informados"
    if len(names) <= MAX_AUTHORS_SHOWN:
        return ", ".join(names)
    return ", ".join(names[:MAX_AUTHORS_SHOWN]) + f" et al. (+{len(names) - MAX_AUTHORS_SHOWN})"


def _long_date(d: Any) -> str:
    return f"{WEEKDAYS_PT[d.weekday()]}, {d.day} de {MONTHS_PT[d.month - 1]} de {d.year}"


def _md_escape(text: str) -> str:
    for ch in ("\\", "[", "]", "*", "_", "`"):
        text = text.replace(ch, "\\" + ch)
    return text


class DigestRenderer:
    def __init__(self, timezone: ZoneInfo, summary_chars: int = DEFAULT_MAX_CHARS):
        self._tz = timezone
        self._summary_chars = summary_chars
        loader = FileSystemLoader(TEMPLATES_DIR)
        self._html_env = Environment(
            loader=loader,
            autoescape=select_autoescape(["html", "j2"], default=True),
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._text_env = Environment(
            loader=loader,
            autoescape=False,  # noqa: S701 - Markdown/plain text; Markdown escaped by the md filter
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._text_env.filters["md"] = _md_escape

    def _context(self, digest: Digest, generated_at: datetime) -> dict[str, Any]:
        papers = []
        for entry in digest.entries:
            p = entry.paper
            papers.append(
                {
                    "position": entry.position,
                    "title": p.title,
                    "url": p.paper_url,
                    "pdf_url": p.pdf_url,
                    "authors": _format_authors(p.author_names),
                    "categories": p.categories,
                    "primary_category": p.primary_category or p.categories[0],
                    "summary": condense(p.abstract, self._summary_chars),
                    "published": p.published_at.astimezone(self._tz).strftime("%d/%m/%Y"),
                    "updated": (
                        p.updated_at.astimezone(self._tz).strftime("%d/%m/%Y")
                        if p.version > 1
                        else None
                    ),
                    "version": p.version,
                    "arxiv_id": p.arxiv_id,
                    "matched_keywords": entry.matched_keywords,
                }
            )
        return {
            "digest_date": digest.digest_date.strftime("%d/%m/%Y"),
            "digest_date_iso": digest.digest_date.isoformat(),
            "digest_date_long": _long_date(digest.digest_date),
            "generated_at": generated_at.astimezone(self._tz).strftime("%d/%m/%Y %H:%M"),
            "timezone": str(self._tz),
            "total_papers": digest.total_papers,
            "selected_papers": len(digest.entries),
            "strategy": digest.selection_strategy,
            "papers": papers,
        }

    def subject(self, digest: Digest) -> str:
        n = len(digest.entries)
        when = digest.digest_date.strftime("%d/%m/%Y")
        if n == 0:
            return f"Research Digest — {when} — nenhum paper novo"
        return f"Research Digest — {when} — {n} paper{'s' if n != 1 else ''}"

    def render(self, digest: Digest, generated_at: datetime) -> RenderedDigest:
        ctx = self._context(digest, generated_at)
        ctx["subject"] = self.subject(digest)
        return RenderedDigest(
            subject=ctx["subject"],
            markdown=self._text_env.get_template("digest.md.j2").render(**ctx),
            html=self._html_env.get_template("digest.html.j2").render(**ctx),
            text=self._text_env.get_template("digest.txt.j2").render(**ctx),
        )


def unique_path(directory: Path, stem: str, suffix: str) -> Path:
    """Return directory/stem.suffix, or stem-2, stem-3... if it already exists.

    Previously generated digests are never overwritten.
    """
    directory.mkdir(parents=True, exist_ok=True)
    candidate = directory / f"{stem}{suffix}"
    counter = 2
    while candidate.exists():
        candidate = directory / f"{stem}-{counter}{suffix}"
        counter += 1
    return candidate


def save_digest_files(rendered: RenderedDigest, directory: Path, stem: str) -> tuple[Path, Path]:
    md_path = unique_path(directory, stem, ".md")
    md_path.write_text(rendered.markdown, encoding="utf-8")
    html_path = md_path.with_suffix(".html")
    html_path.write_text(rendered.html, encoding="utf-8")
    return md_path, html_path
