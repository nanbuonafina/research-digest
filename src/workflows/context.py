"""Composition root: wires concrete implementations behind the ports.

Everything the workflows need is reached through ``AppContext``; tests build an
``AppContext`` with in-memory repositories, a fake paper source and a fake
e-mail provider instead.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from src.collectors.arxiv_collector import ArxivClient
from src.core.config import Settings
from src.digest.generator import DigestRenderer
from src.domain.ports import Repositories
from src.notifications.interfaces import EmailProvider
from src.selection.baseline import BaselineSelectionEngine
from src.selection.interfaces import SelectionEngine


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass
class AppContext:
    settings: Settings
    repos: Repositories
    source_factory: Callable[[], ArxivClient]
    email_provider_factory: Callable[[], EmailProvider]
    selection_engine: SelectionEngine = field(default_factory=BaselineSelectionEngine)
    renderer: DigestRenderer | None = None
    now: Callable[[], datetime] = utc_now
    trigger: str = "manual"

    def __post_init__(self) -> None:
        if self.renderer is None:
            self.renderer = DigestRenderer(self.settings.tz)

    def local_today(self):  # -> date
        return self.now().astimezone(self.settings.tz).date()


def arxiv_client_factory(settings: Settings) -> Callable[[], ArxivClient]:
    def factory() -> ArxivClient:
        return ArxivClient(
            base_url=settings.arxiv_base_url,
            page_size=settings.arxiv_max_results,
            max_total=settings.arxiv_max_total_results,
            max_retries=settings.arxiv_max_retries,
            request_delay=settings.arxiv_request_delay_seconds,
            timeout=settings.arxiv_timeout_seconds,
        )

    return factory


def build_context(settings: Settings, trigger: str = "manual") -> AppContext:
    # Imported lazily so commands/tests that do not touch Supabase do not need it.
    from src.database.client import create_supabase_client
    from src.database.repositories import SupabaseRepositories
    from src.notifications.factory import create_email_provider

    repos = SupabaseRepositories(create_supabase_client(settings))
    return AppContext(
        settings=settings,
        repos=repos,
        source_factory=arxiv_client_factory(settings),
        email_provider_factory=lambda: create_email_provider(settings),
        trigger=trigger,
    )
