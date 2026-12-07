"""Deterministic abstract condensation (no LLM in V1).

Strategy: lightly clean LaTeX markup, split the abstract into sentences, and
keep whole leading sentences while they fit in ``max_chars`` (~two lines of an
e-mail). If even the first sentence is too long, cut it at a word boundary and
append an ellipsis. The original abstract in the database is never modified.
"""

from __future__ import annotations

import re

DEFAULT_MAX_CHARS = 220  # ~two lines in a 600px e-mail column

_LATEX_CMD_WITH_ARG = re.compile(
    r"\\(?:textbf|textit|emph|texttt|mathrm|mathbf|text|url)\{([^{}]*)\}"
)
_LATEX_CMD = re.compile(r"\\[a-zA-Z]+\s?")
_LATEX_SPACING = re.compile(r"\\[,;:! ]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])")
# Abbreviations that end with a period but do not end a sentence.
_ABBREVIATIONS = ("e.g.", "i.e.", "et al.", "etc.", "vs.", "Fig.", "Eq.", "cf.", "approx.")


def clean_latex(text: str) -> str:
    text = _LATEX_CMD_WITH_ARG.sub(r"\1", text)
    text = _LATEX_SPACING.sub(" ", text)
    text = text.replace("$", "")
    text = _LATEX_CMD.sub("", text)
    text = text.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    raw = _SENTENCE_SPLIT.split(text)
    sentences: list[str] = []
    for part in raw:
        if sentences and sentences[-1].endswith(_ABBREVIATIONS):
            sentences[-1] = f"{sentences[-1]} {part}"
        else:
            sentences.append(part)
    return [s.strip() for s in sentences if s.strip()]


def _truncate(text: str, max_chars: int) -> str:
    if len(text) <= max_chars:
        return text
    cut = text[: max_chars - 1]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:-–—(") + "…"


def condense(abstract: str, max_chars: int = DEFAULT_MAX_CHARS) -> str:
    text = clean_latex(abstract)
    if len(text) <= max_chars:
        return text
    summary = ""
    for sentence in split_sentences(text):
        candidate = f"{summary} {sentence}".strip()
        if len(candidate) > max_chars:
            break
        summary = candidate
    return summary or _truncate(text, max_chars)
