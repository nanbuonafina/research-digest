"""Shared helpers for Supabase repositories."""

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from datetime import datetime
from typing import Any, TypeVar

import httpx
from postgrest import APIError

from src.core.exceptions import RepositoryError

T = TypeVar("T")

# PostgREST encodes ``in.(...)`` filters in the URL: keep chunks small.
ID_CHUNK = 100
WRITE_CHUNK = 200
PAGE_SIZE = 1000  # PostgREST default max-rows


def chunks(items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def run(operation: str, fn: Callable[[], Any]) -> Any:
    """Execute a PostgREST call, translating driver errors into RepositoryError."""
    try:
        return fn()
    except APIError as exc:
        detail = getattr(exc, "message", None) or str(exc)
        code = getattr(exc, "code", None)
        raise RepositoryError(f"{operation} failed ({code}): {detail}") from exc
    except (httpx.HTTPError, OSError) as exc:
        raise RepositoryError(f"{operation} failed: {type(exc).__name__}: {exc}") from exc


def ts(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def parse_ts(value: str | None) -> datetime | None:
    if value is None:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
