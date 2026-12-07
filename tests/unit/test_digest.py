"""Summarizer and Markdown/HTML rendering."""

from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from src.digest.generator import DigestRenderer, save_digest_files, unique_path
from src.digest.summarizer import clean_latex, condense, split_sentences
from src.domain.models import Author, Digest, DigestEntry
from tests.conftest import make_paper

TZ = ZoneInfo("America/Recife")
GENERATED = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)


def make_digest(n: int = 2, **kw) -> Digest:
    entries = [
        DigestEntry(
            paper=make_paper(
                f"2612.0000{i}",
                title=f"Paper <b>{i}</b> & agents",
                abstract=("First sentence about agents. " * 3 + "Second detail sentence. ") * 4,
                authors=[Author(name=f"Author {j}") for j in range(8 if i == 1 else 2)],
                categories=["cs.AI", "cs.LG"],
            ),
            position=i,
            score=2.0,
            matched_keywords=["agent"],
        )
        for i in range(1, n + 1)
    ]
    data = dict(
        digest_date=date(2026, 12, 7),
        total_papers=40,
        selected_papers=n,
        entries=entries,
        selection_strategy="baseline/keyword-1",
    )
    data.update(kw)
    return Digest(**data)


# -- summarizer ---------------------------------------------------------------


def test_condense_short_abstract_unchanged():
    assert condense("Short abstract.") == "Short abstract."


def test_condense_keeps_whole_sentences_within_limit():
    abstract = "We propose X. " + "It works well on many benchmarks across domains. " * 10
    out = condense(abstract, max_chars=120)
    assert len(out) <= 120
    assert out.endswith(".")
    assert out.startswith("We propose X.")


def test_condense_truncates_long_first_sentence_at_word_boundary():
    abstract = "word " * 200
    out = condense(abstract.strip() + ".", max_chars=100)
    assert len(out) <= 100 and out.endswith("…") and "  " not in out
    assert not out[:-1].endswith(" ")


def test_condense_is_deterministic():
    text = "Alpha beta. Gamma delta epsilon. " * 20
    assert condense(text) == condense(text)


def test_split_sentences_handles_abbreviations():
    s = split_sentences("We compare methods, e.g. RAG and FT. Results are strong. See Fig. 2 too.")
    assert s == ["We compare methods, e.g. RAG and FT.", "Results are strong.", "See Fig. 2 too."]


def test_clean_latex():
    assert clean_latex(r"Up to 3.5\,dB with $\mathbf{x}$ and \emph{novel} $O(n^2)$") == (
        "Up to 3.5 dB with x and novel O(n^2)"
    )


# -- rendering -----------------------------------------------------------------


@pytest.fixture
def renderer() -> DigestRenderer:
    return DigestRenderer(TZ)


def test_markdown_contains_required_fields(renderer):
    md = renderer.render(make_digest(), GENERATED).markdown
    assert "# Research Digest — 07/12/2026" in md
    assert "**Artigos encontrados (elegíveis):** 40" in md
    assert "**Artigos selecionados:** 2" in md
    assert "[Paper <b>1</b> & agents](https://arxiv.org/abs/2612.00001)" in md
    assert (
        "**Autores:** Author 0, Author 1, Author 2, Author 3, Author 4, Author 5 et al. (+2)" in md
    )
    assert "**Categorias:** cs.AI, cs.LG" in md
    assert "**Publicado em:** 04/12/2026" in md
    assert "[PDF](https://arxiv.org/pdf/2612.00001)" in md
    assert "gerado em 07/12/2026 08:00 (America/Recife)" in md


def test_html_escapes_content_and_has_links(renderer):
    html = renderer.render(make_digest(), GENERATED).html
    assert "Paper &lt;b&gt;1&lt;/b&gt; &amp; agents" in html
    assert "<b>1</b>" not in html
    assert 'href="https://arxiv.org/abs/2612.00001"' in html
    assert 'href="https://arxiv.org/pdf/2612.00002"' in html
    assert 'name="viewport"' in html  # responsive
    assert html.count("Ler no arXiv") == 2  # one independent block per paper


def test_summary_is_condensed_in_output(renderer):
    digest = make_digest(1)
    rendered = renderer.render(digest, GENERATED)
    full = digest.entries[0].paper.abstract
    assert full not in rendered.html and full not in rendered.markdown
    assert condense(full) in rendered.markdown


def test_empty_digest(renderer):
    rendered = renderer.render(make_digest(0, total_papers=0), GENERATED)
    assert "Nenhum artigo novo" in rendered.markdown
    assert "Nenhum artigo novo" in rendered.html
    assert "nenhum paper novo" in rendered.subject


def test_subject(renderer):
    assert renderer.subject(make_digest(1)) == "Research Digest — 07/12/2026 — 1 paper"
    assert renderer.subject(make_digest(3)) == "Research Digest — 07/12/2026 — 3 papers"


def test_plain_text_alternative(renderer):
    text = renderer.render(make_digest(), GENERATED).text
    assert "https://arxiv.org/abs/2612.00002" in text
    assert "<table" not in text and "href=" not in text


def test_files_are_never_overwritten(tmp_path, renderer):
    rendered = renderer.render(make_digest(), GENERATED)
    md1, html1 = save_digest_files(rendered, tmp_path, "2026-12-07")
    md2, _ = save_digest_files(rendered, tmp_path, "2026-12-07")
    assert md1.name == "2026-12-07.md" and html1.name == "2026-12-07.html"
    assert md2.name == "2026-12-07-2.md"
    assert unique_path(tmp_path, "2026-12-07", ".md").name == "2026-12-07-3.md"
