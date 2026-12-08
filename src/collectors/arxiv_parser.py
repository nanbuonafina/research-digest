"""Parser for the arXiv API Atom feed.

Uses ``defusedxml`` so a malicious/malformed payload cannot trigger XML entity
expansion attacks.
"""

from __future__ import annotations

from xml.etree.ElementTree import Element

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from src.collectors.schemas import FeedPage, RawArxivEntry, RawAuthor
from src.core.exceptions import CollectorError, ParseError

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
    "arxiv": "http://arxiv.org/schemas/atom",
}


def _text(element: Element | None) -> str | None:
    if element is None or element.text is None:
        return None
    return element.text


def _int(root: Element, path: str, default: int = 0) -> int:
    value = _text(root.find(path, NS))
    try:
        return int(value) if value is not None else default
    except ValueError:
        return default


def parse_feed(xml_text: str | bytes) -> FeedPage:
    try:
        root = ElementTree.fromstring(xml_text)
    except (ElementTree.ParseError, DefusedXmlException) as exc:
        raise ParseError(f"invalid arXiv Atom payload: {exc}") from exc

    if root.tag != f"{{{NS['atom']}}}feed":
        raise ParseError(f"unexpected root element: {root.tag}")

    entries: list[RawArxivEntry] = []
    for entry in root.findall("atom:entry", NS):
        entry_id = _text(entry.find("atom:id", NS)) or ""
        # The API reports query errors as a single pseudo-entry.
        if "/api/errors" in entry_id:
            message = _text(entry.find("atom:summary", NS)) or "unknown error"
            raise CollectorError(f"arXiv API error: {message.strip()}")
        entries.append(_parse_entry(entry))

    return FeedPage(
        total_results=_int(root, "opensearch:totalResults"),
        start_index=_int(root, "opensearch:startIndex"),
        items_per_page=_int(root, "opensearch:itemsPerPage"),
        entries=entries,
    )


def _parse_entry(entry: Element) -> RawArxivEntry:
    authors = tuple(
        RawAuthor(
            name=_text(a.find("atom:name", NS)) or "",
            affiliation=_text(a.find("arxiv:affiliation", NS)),
        )
        for a in entry.findall("atom:author", NS)
    )
    categories = tuple(
        c.get("term", "") for c in entry.findall("atom:category", NS) if c.get("term")
    )
    primary = entry.find("arxiv:primary_category", NS)

    abs_url = pdf_url = doi_url = None
    for link in entry.findall("atom:link", NS):
        rel, title, href = link.get("rel"), link.get("title"), link.get("href")
        if title == "pdf" or link.get("type") == "application/pdf":
            pdf_url = href
        elif title == "doi":
            doi_url = href
        elif rel == "alternate":
            abs_url = href

    doi = _text(entry.find("arxiv:doi", NS))
    if doi is None and doi_url:
        doi = doi_url.rsplit("doi.org/", 1)[-1]

    return RawArxivEntry(
        entry_id=_text(entry.find("atom:id", NS)) or "",
        title=_text(entry.find("atom:title", NS)) or "",
        summary=_text(entry.find("atom:summary", NS)) or "",
        published=_text(entry.find("atom:published", NS)) or "",
        updated=_text(entry.find("atom:updated", NS)) or "",
        authors=authors,
        categories=categories,
        primary_category=primary.get("term") if primary is not None else None,
        abs_url=abs_url,
        pdf_url=pdf_url,
        doi=doi,
        journal_ref=_text(entry.find("arxiv:journal_ref", NS)),
        comment=_text(entry.find("arxiv:comment", NS)),
    )
