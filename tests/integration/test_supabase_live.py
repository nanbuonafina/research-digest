"""Integration tests against a REAL Supabase project.

Skipped unless ``RUN_INTEGRATION=1`` and SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY
are configured (e.g. in .env) and migration 001 has been applied.

    $env:RUN_INTEGRATION=1; .venv\\Scripts\\python -m pytest tests/integration -v

Test rows use arXiv ids in the reserved range ``0001.9xxxx`` (old-style 4-digit
YYMM ``0001`` = January 2000 never had 5-digit numbers), and are removed at the
end. These tests verify what mocks cannot: constraints, foreign keys, the
``unsent_papers`` view, upsert semantics, and that the anon role cannot read.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest

from src.core.config import Settings
from src.core.exceptions import RepositoryError
from src.database.client import create_supabase_client
from src.database.repositories import SupabaseRepositories
from src.domain.models import Digest, DigestEntry, DigestStatus, Feedback
from tests.conftest import make_paper

pytestmark = pytest.mark.integration

TEST_IDS = [f"0001.9{i:04d}" for i in range(1, 4)]
TEST_DATE = date(1999, 1, 1)  # digest date reserved for tests


def _dotenv_value(name: str) -> str | None:
    from dotenv import dotenv_values

    from src.core.config import PROJECT_ROOT

    return os.environ.get(name) or dotenv_values(PROJECT_ROOT / ".env").get(name)


def _settings() -> Settings | None:
    if os.environ.get("RUN_INTEGRATION") != "1":
        return None
    s = Settings()
    return None if s.supabase_problems() else s


SETTINGS = _settings()
skip = pytest.mark.skipif(
    SETTINGS is None, reason="RUN_INTEGRATION=1 and Supabase credentials required"
)


def _cleanup(client) -> None:
    digest = client.table("digest_history").select("id").eq("digest_date", TEST_DATE.isoformat())
    for row in digest.execute().data:
        client.table("digest_history").delete().eq("id", row["id"]).execute()
    papers = client.table("papers").select("id").in_("arxiv_id", TEST_IDS).execute().data
    ids = [r["id"] for r in papers]
    if ids:
        client.table("paper_feedback").delete().in_("paper_id", ids).execute()
        client.table("papers").delete().in_("id", ids).execute()


@pytest.fixture(scope="module")
def live():
    client = create_supabase_client(SETTINGS)
    _cleanup(client)
    yield client, SupabaseRepositories(client)
    _cleanup(client)


@skip
def test_schema_is_applied(live):
    _, repos = live
    repos.ping()


@skip
def test_upsert_insert_then_update_preserves_id(live):
    _, repos = live
    t = datetime(2000, 1, 5, tzinfo=UTC)
    repos.papers.upsert([make_paper(TEST_IDS[0], published_at=t, updated_at=t)])
    first = repos.papers.get_existing([TEST_IDS[0]])[TEST_IDS[0]]
    repos.papers.upsert(
        [
            make_paper(
                TEST_IDS[0],
                version=2,
                title="Updated",
                published_at=t,
                updated_at=datetime(2000, 1, 9, tzinfo=UTC),
            )
        ]
    )
    second = repos.papers.get_existing([TEST_IDS[0]])[TEST_IDS[0]]
    assert first[0] == second[0] and second[1] == 2
    assert repos.papers.get_by_arxiv_ids([TEST_IDS[0]])[TEST_IDS[0]].title == "Updated"


@skip
def test_check_constraint_rejects_invalid_row(live):
    client, _ = live
    with pytest.raises(Exception, match="papers_arxiv_id_format|check"):
        client.table("papers").insert(
            {
                "arxiv_id": "not-valid",
                "title": "x",
                "abstract": "x",
                "categories": ["cs.AI"],
                "published_at": "2000-01-01T00:00:00Z",
                "updated_at": "2000-01-01T00:00:00Z",
                "paper_url": "https://arxiv.org/abs/x",
            }
        ).execute()


@skip
def test_feedback_fk_and_duplicate_hash(live):
    _, repos = live
    repos.papers.upsert([make_paper(TEST_IDS[1])])
    paper = repos.papers.get_by_arxiv_ids([TEST_IDS[1]])[TEST_IDS[1]]
    fb = Feedback(
        paper_id=paper.id, is_relevant=True, reason="it", import_hash=f"it-{uuid.uuid4()}"
    )
    assert repos.feedback.insert_many([fb]) == 1
    with pytest.raises(RepositoryError):
        repos.feedback.insert_many([fb])  # unique import_hash
    with pytest.raises(RepositoryError):
        repos.feedback.insert_many(
            [Feedback(paper_id=uuid.uuid4(), is_relevant=False, import_hash=f"it-{uuid.uuid4()}")]
        )  # FK


@skip
def test_digest_lifecycle_and_unsent_view(live):
    client, repos = live
    t = datetime(2000, 1, 6, tzinfo=UTC)
    repos.papers.upsert([make_paper(TEST_IDS[2], published_at=t, updated_at=t)])
    paper = repos.papers.get_by_arxiv_ids([TEST_IDS[2]])[TEST_IDS[2]]

    def unsent_ids():
        rows = client.table("unsent_papers").select("arxiv_id").in_("arxiv_id", TEST_IDS)
        return {r["arxiv_id"] for r in rows.execute().data}

    assert TEST_IDS[2] in unsent_ids()
    digest = repos.digests.create(
        Digest(
            digest_date=TEST_DATE,
            total_papers=1,
            selected_papers=1,
            entries=[DigestEntry(paper=paper, position=1)],
        )
    )
    with pytest.raises(RepositoryError):  # one digest per date
        repos.digests.create(Digest(digest_date=TEST_DATE))
    assert TEST_IDS[2] in unsent_ids()  # generated but not sent: still eligible
    with pytest.raises(RepositoryError):  # 'sent' requires sent_at
        repos.digests.update_status(digest.id, DigestStatus.SENT)
    repos.digests.update_status(
        digest.id, DigestStatus.SENT, sent_at=datetime.now(UTC), email_recipient="it@example.com"
    )
    assert TEST_IDS[2] not in unsent_ids()
    loaded = repos.digests.get_by_date(TEST_DATE)
    assert loaded.status is DigestStatus.SENT and loaded.entries[0].paper.arxiv_id == TEST_IDS[2]


@skip
def test_anon_role_cannot_read_tables():
    """RLS: without the service role, data must not be readable.

    Needs SUPABASE_ANON_KEY (the public 'anon'/publishable key) in the environment.
    """
    anon = os.environ.get("SUPABASE_ANON_KEY") or _dotenv_value("SUPABASE_PUBLISHABLE_KEY")
    if not anon:
        pytest.skip("SUPABASE_ANON_KEY / SUPABASE_PUBLISHABLE_KEY not set")
    r = httpx.get(
        f"{SETTINGS.supabase_url}/rest/v1/papers?select=id&limit=1",
        headers={"apikey": anon, "Authorization": f"Bearer {anon}"},
    )
    assert r.status_code in (401, 403) or r.json() == []
