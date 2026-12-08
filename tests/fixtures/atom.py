"""Builders for realistic arXiv Atom payloads (same structure as the live API).

The papers are synthetic — no real titles/abstracts are copied — but every
element, namespace and attribute mirrors what export.arxiv.org returns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from xml.sax.saxutils import escape


@dataclass
class EntrySpec:
    arxiv_id: str = "2612.01234"
    version: int = 1
    title: str = "Tool-Augmented Large Language Model Agents for\n  Reproducible Benchmarking"
    summary: str = (
        "  We study how large language model agents use external tools when solving\n"
        "multi-step tasks. We propose a benchmark with 1,200 tasks and evaluate\n"
        "eight agent architectures. Results show that retrieval-augmented planning\n"
        "improves success by 14 points. Code and data are released.\n  "
    )
    published: str = "2026-12-03T17:59:59Z"
    updated: str | None = None
    authors: list[tuple[str, str | None]] = field(
        default_factory=lambda: [("Ana Souza", "UFPE"), ("Bruno Lima", None), ("Chen Wei", None)]
    )
    categories: list[str] = field(default_factory=lambda: ["cs.CL", "cs.AI", "cs.LG"])
    primary: str = "cs.CL"
    with_pdf: bool = True
    doi: str | None = None
    journal_ref: str | None = None
    comment: str | None = "12 pages, 4 figures"


def entry_xml(spec: EntrySpec) -> str:
    vid = f"{spec.arxiv_id}v{spec.version}"
    updated = spec.updated or spec.published
    authors = "".join(
        f"<author><name>{escape(n)}</name>"
        + (f"<arxiv:affiliation>{escape(a)}</arxiv:affiliation>" if a else "")
        + "</author>"
        for n, a in spec.authors
    )
    cats = "".join(
        f'<category term="{c}" scheme="http://arxiv.org/schemas/atom"/>' for c in spec.categories
    )
    pdf = (
        f'<link href="https://arxiv.org/pdf/{vid}" rel="related" type="application/pdf" '
        f'title="pdf"/>'
        if spec.with_pdf
        else ""
    )
    extra = ""
    if spec.doi:
        extra += f"<arxiv:doi>{spec.doi}</arxiv:doi>"
    if spec.journal_ref:
        extra += f"<arxiv:journal_ref>{escape(spec.journal_ref)}</arxiv:journal_ref>"
    if spec.comment:
        extra += f"<arxiv:comment>{escape(spec.comment)}</arxiv:comment>"
    return f"""
  <entry>
    <id>http://arxiv.org/abs/{vid}</id>
    <title>{escape(spec.title)}</title>
    <updated>{updated}</updated>
    <link href="https://arxiv.org/abs/{vid}" rel="alternate" type="text/html"/>
    {pdf}
    <summary>{escape(spec.summary)}</summary>
    {cats}
    <published>{spec.published}</published>
    {extra}
    <arxiv:primary_category term="{spec.primary}"/>
    {authors}
  </entry>"""


def feed_xml(entries: list[EntrySpec], total: int | None = None, start: int = 0) -> str:
    total = len(entries) if total is None else total
    body = "".join(entry_xml(e) for e in entries)
    return f"""<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/" xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <id>https://arxiv.org/api/test</id>
  <title>arXiv Query: search_query=cat:cs.AI</title>
  <updated>2026-12-07T21:25:31Z</updated>
  <opensearch:itemsPerPage>{len(entries)}</opensearch:itemsPerPage>
  <opensearch:totalResults>{total}</opensearch:totalResults>
  <opensearch:startIndex>{start}</opensearch:startIndex>{body}
</feed>"""


ERROR_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom" xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">
  <id>http://arxiv.org/api/errors</id>
  <title>Error</title>
  <opensearch:totalResults>1</opensearch:totalResults>
  <opensearch:startIndex>0</opensearch:startIndex>
  <opensearch:itemsPerPage>1</opensearch:itemsPerPage>
  <entry>
    <id>http://arxiv.org/api/errors#incorrect_id_format_for_1234.12345</id>
    <title>Error</title>
    <summary>incorrect id format for 1234.12345</summary>
    <updated>2026-12-07T00:00:00-05:00</updated>
  </entry>
</feed>"""
