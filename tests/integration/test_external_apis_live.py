"""Live checks of external APIs (arXiv, Resend). Skipped unless RUN_INTEGRATION=1.

The Resend test sends a REAL e-mail to EMAIL_TO, so it additionally requires
RUN_EMAIL_TEST=1.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta

import pytest

from src.collectors.arxiv_collector import ArxivClient
from src.collectors.schemas import ArxivQuery
from src.core.config import Settings
from src.notifications.factory import create_email_provider
from src.notifications.interfaces import EmailMessage
from src.processors.normalizer import normalize_entries

pytestmark = pytest.mark.integration
RUN = os.environ.get("RUN_INTEGRATION") == "1"


@pytest.mark.skipif(not RUN, reason="RUN_INTEGRATION=1 required")
def test_arxiv_live_small_query():
    now = datetime.now(UTC)
    with ArxivClient(
        base_url="https://export.arxiv.org/api/query", page_size=10, max_total=10
    ) as client:
        result = client.fetch(
            ArxivQuery(categories=("cs.CL",), window_start=now - timedelta(days=10))
        )
    normalized = normalize_entries(result.entries, collected_at=now)
    assert result.pages_fetched == 1
    assert normalized.invalid == 0 and normalized.papers


@pytest.mark.skipif(
    not (RUN and os.environ.get("RUN_EMAIL_TEST") == "1"),
    reason="RUN_INTEGRATION=1 and RUN_EMAIL_TEST=1 required (sends a real e-mail)",
)
def test_resend_live_send():
    settings = Settings()
    provider = create_email_provider(settings)
    result = provider.send(
        EmailMessage(
            sender=settings.email_from,
            to=tuple(settings.email_to),
            subject="Research Digest — integration test",
            html="<p>Integration test of the Research Digest e-mail provider.</p>",
            text="Integration test of the Research Digest e-mail provider.",
        )
    )
    assert result.message_id
