"""Embedding contracts (V3). No implementation in V1 — see docs/future_ml.md.

Embeddings are derived data: they are stored in their own table
(``paper_embeddings``, keyed by paper_id + model) so that the ``papers`` table
never changes and several models can coexist.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol
from uuid import UUID


class Embedder(Protocol):
    model_name: str  # e.g. "sentence-transformers/all-MiniLM-L6-v2"
    dimension: int

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Deterministic, L2-normalized vectors, one per input text."""
        ...


class EmbeddingStore(Protocol):
    def upsert(self, model_name: str, vectors: dict[UUID, list[float]]) -> None: ...

    def missing(self, model_name: str, paper_ids: Sequence[UUID]) -> list[UUID]:
        """Papers that still need an embedding for this model."""
        ...

    def nearest(self, model_name: str, query: list[float], k: int) -> list[tuple[UUID, float]]:
        """Top-k papers by cosine similarity (pgvector in V3)."""
        ...
