from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

from src.collectors.arxiv_parser import parse_feed
from src.core.config import Settings
from src.domain.models import Author, Paper
from src.workflows.context import AppContext
from tests.fakes import Clock, FakeEmailProvider, FakeSource, MemoryRepositories
from tests.fixtures.atom import EntrySpec, feed_xml

# Unit tests must never read the developer's real .env.
os.environ.setdefault("APP_ENV", "test")


def make_settings(tmp_path: Path, **overrides) -> Settings:
    profile = tmp_path / "interest_profile.md"
    if not profile.exists():
        profile.write_text("# Research Interest Profile\n\n- AI Agents\n", encoding="utf-8")
    values = dict(
        app_env="test",
        supabase_url="https://example.supabase.co",
        supabase_service_role_key="test-service-role",
        resend_api_key="re_test_key_123456",
        email_from="Research Digest <digest@example.com>",
        email_to="reader@example.com",
        digest_output_dir=tmp_path / "digests",
        interest_profile_path=profile,
        log_dir=tmp_path / "logs",
        selection_keywords="agent,benchmark",
    )
    values.update(overrides)
    return Settings(_env_file=None, **values)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(tmp_path)


@pytest.fixture
def clock() -> Clock:
    # Monday 2026-12-07 08:00 America/Recife == 11:00 UTC
    return Clock(datetime(2026, 12, 7, 11, 0, tzinfo=UTC))


def entries(*specs: EntrySpec):
    return parse_feed(feed_xml(list(specs))).entries


@pytest.fixture
def repos() -> MemoryRepositories:
    return MemoryRepositories()


@pytest.fixture
def email() -> FakeEmailProvider:
    return FakeEmailProvider()


@pytest.fixture
def source() -> FakeSource:
    return FakeSource(
        entries(
            EntrySpec(
                arxiv_id="2612.00001",
                published="2026-12-04T10:00:00Z",
                title="A Benchmark for Multi-Agent Coordination",
            ),
            EntrySpec(
                arxiv_id="2612.00002",
                published="2026-12-04T09:00:00Z",
                title="Efficient Convolution Kernels",
                categories=["cs.CV"],
                primary="cs.CV",
                summary="We speed up convolutions on mobile GPUs.",
            ),
            EntrySpec(
                arxiv_id="2612.00003",
                published="2026-12-03T09:00:00Z",
                title="Retrieval for Code Search",
                categories=["cs.SE", "cs.IR"],
                primary="cs.SE",
                summary="We study code retrieval with dense models.",
            ),
        )
    )


@pytest.fixture
def ctx(settings, repos, source, email, clock) -> AppContext:
    return AppContext(
        settings=settings,
        repos=repos,
        source_factory=lambda: source,
        email_provider_factory=lambda: email,
        now=clock,
    )


def make_paper(arxiv_id="2612.00001", **kw) -> Paper:
    data = dict(
        arxiv_id=arxiv_id,
        title=f"Paper {arxiv_id}",
        abstract="An abstract about agents. It has two sentences.",
        authors=[Author(name="Ana Souza")],
        categories=["cs.AI"],
        primary_category="cs.AI",
        published_at=datetime(2026, 12, 4, 10, tzinfo=UTC),
        updated_at=datetime(2026, 12, 4, 10, tzinfo=UTC),
        paper_url=f"https://arxiv.org/abs/{arxiv_id}",
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
    )
    data.update(kw)
    return Paper(**data)
