"""Supabase repositories against a mocked PostgREST API.

The real supabase-py client is used; only HTTP is intercepted (respx). This
verifies the exact REST calls (upsert conflict target, filters, ordering,
error translation) without a live database. Live-database behaviour
(constraints, FKs, RLS) is covered by tests/integration.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

import httpx
import pytest
import respx

from src.core.exceptions import RepositoryError
from src.database.client import create_supabase_client
from src.database.repositories import SupabaseRepositories
from src.database.repositories.papers import paper_to_row, row_to_paper
from src.domain.models import (
    CollectionRun,
    Delivery,
    Digest,
    DigestEntry,
    DigestStatus,
    Feedback,
    InterestProfile,
    RunStatus,
)
from tests.conftest import make_paper

BASE = "https://example.supabase.co/rest/v1"


@pytest.fixture
def repos(settings) -> SupabaseRepositories:
    return SupabaseRepositories(create_supabase_client(settings))


def paper_row(arxiv_id="2612.00001", **kw):
    row = paper_to_row(make_paper(arxiv_id))
    row.update(id=str(uuid.uuid4()), created_at="2026-12-07T11:00:00+00:00")
    row.update(kw)
    return row


def body(call) -> object:
    return json.loads(call.request.content)


@respx.mock
def test_upsert_uses_arxiv_id_conflict_and_merge(repos):
    route = respx.post(f"{BASE}/papers").mock(return_value=httpx.Response(201))
    repos.papers.upsert([make_paper("2612.00001"), make_paper("2612.00002")])
    req = route.calls[0].request
    assert req.url.params["on_conflict"] == "arxiv_id"
    assert "resolution=merge-duplicates" in req.headers["prefer"]
    rows = body(route.calls[0])
    assert [r["arxiv_id"] for r in rows] == ["2612.00001", "2612.00002"]
    # identity columns are never sent -> feedback/digest FKs are never disturbed
    assert all("id" not in r and "created_at" not in r for r in rows)
    assert rows[0]["authors"] == [{"name": "Ana Souza"}]


@respx.mock
def test_upsert_is_chunked(repos):
    route = respx.post(f"{BASE}/papers").mock(return_value=httpx.Response(201))
    repos.papers.upsert([make_paper(f"2612.{i:05d}") for i in range(1, 451)])
    assert [len(body(c)) for c in route.calls] == [200, 200, 50]


@respx.mock
def test_get_existing_maps_rows(repos):
    pid = str(uuid.uuid4())
    route = respx.get(f"{BASE}/papers").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": pid,
                    "arxiv_id": "2612.00001",
                    "version": 2,
                    "updated_at": "2026-12-05T08:00:00+00:00",
                }
            ],
        )
    )
    existing = repos.papers.get_existing(["2612.00001", "2612.00002", "2612.00001"])
    assert existing == {"2612.00001": (uuid.UUID(pid), 2, datetime(2026, 12, 5, 8, tzinfo=UTC))}
    assert route.calls[0].request.url.params["arxiv_id"] == "in.(2612.00001,2612.00002)"


@respx.mock
def test_find_unsent_candidates_queries_view_with_filters(repos):
    route = respx.get(f"{BASE}/unsent_papers").mock(
        return_value=httpx.Response(200, json=[paper_row()])
    )
    since = datetime(2026, 11, 30, tzinfo=UTC)
    papers = repos.papers.find_unsent_candidates(
        published_since=since, categories=["cs.AI", "cs.CL"], limit=50
    )
    assert papers[0].arxiv_id == "2612.00001" and papers[0].id is not None
    params = route.calls[0].request.url.params
    assert params["published_at"] == f"gte.{since.isoformat()}"
    assert params["categories"] == "ov.{cs.AI,cs.CL}"
    assert params["order"] == "published_at.desc,arxiv_id.asc"


@respx.mock
def test_api_error_is_translated(repos):
    respx.post(f"{BASE}/papers").mock(
        return_value=httpx.Response(
            400,
            json={
                "code": "23514",
                "message": "violates check constraint",
                "details": None,
                "hint": None,
            },
        )
    )
    with pytest.raises(RepositoryError, match="papers.upsert failed.*check constraint"):
        repos.papers.upsert([make_paper()])


@respx.mock
def test_network_error_is_translated(repos):
    respx.get(f"{BASE}/schema_migrations").mock(side_effect=httpx.ConnectError("dns"))
    with pytest.raises(RepositoryError, match="ConnectError"):
        repos.ping()


@respx.mock
def test_ping_detects_missing_migration(repos):
    respx.get(f"{BASE}/schema_migrations").mock(return_value=httpx.Response(200, json=[]))
    with pytest.raises(RepositoryError, match="missing migrations"):
        repos.ping()


@respx.mock
def test_ping_ok(repos):
    respx.get(f"{BASE}/schema_migrations").mock(
        return_value=httpx.Response(200, json=[{"version": "001"}, {"version": "002"}])
    )
    repos.ping()


@respx.mock
def test_collection_run_lifecycle(repos):
    run_id = str(uuid.uuid4())
    insert = respx.post(f"{BASE}/collection_runs").mock(
        return_value=httpx.Response(201, json=[{"id": run_id}])
    )
    update = respx.patch(f"{BASE}/collection_runs").mock(return_value=httpx.Response(204))
    run = repos.runs.start(CollectionRun(started_at=datetime(2026, 12, 7, tzinfo=UTC)))
    assert str(run.id) == run_id and body(insert.calls[0])["status"] == "running"
    run.status = RunStatus.FAILED
    run.error_message = "x" * 5000
    repos.runs.finish(run)
    sent = body(update.calls[0])
    assert sent["status"] == "failed" and len(sent["error_message"]) == 2000
    assert update.calls[0].request.url.params["id"] == f"eq.{run_id}"


@respx.mock
def test_last_successful_filters_incremental_success(repos):
    route = respx.get(f"{BASE}/collection_runs").mock(return_value=httpx.Response(200, json=[]))
    assert repos.runs.last_successful() is None
    params = route.calls[0].request.url.params
    assert params["status"] == "eq.success" and params["mode"] == "eq.incremental"
    assert params["order"] == "window_end.desc"


@respx.mock
def test_digest_create_inserts_header_and_papers(repos):
    did = str(uuid.uuid4())
    header = respx.post(f"{BASE}/digest_history").mock(
        return_value=httpx.Response(201, json=[{"id": did, "created_at": "2026-12-07T11:00:00Z"}])
    )
    papers = respx.post(f"{BASE}/digest_papers").mock(return_value=httpx.Response(201))
    p = make_paper(id=uuid.uuid4())
    digest = Digest(
        digest_date=date(2026, 12, 7),
        total_papers=5,
        selected_papers=1,
        entries=[DigestEntry(paper=p, position=1, score=2.0, matched_keywords=["agent"])],
    )
    created = repos.digests.create(digest)
    assert str(created.id) == did
    assert body(header.calls[0])["digest_date"] == "2026-12-07"
    assert body(papers.calls[0]) == [
        {
            "digest_id": did,
            "paper_id": str(p.id),
            "position": 1,
            "score": 2.0,
            "matched_keywords": ["agent"],
        }
    ]


@respx.mock
def test_digest_create_rolls_back_header_when_papers_fail(repos):
    did = str(uuid.uuid4())
    respx.post(f"{BASE}/digest_history").mock(return_value=httpx.Response(201, json=[{"id": did}]))
    respx.post(f"{BASE}/digest_papers").mock(
        return_value=httpx.Response(409, json={"code": "23503", "message": "violates foreign key"})
    )
    delete = respx.delete(f"{BASE}/digest_history").mock(return_value=httpx.Response(204))
    digest = Digest(
        digest_date=date(2026, 12, 7),
        total_papers=1,
        selected_papers=1,
        entries=[DigestEntry(paper=make_paper(id=uuid.uuid4()), position=1)],
    )
    with pytest.raises(RepositoryError, match="foreign key"):
        repos.digests.create(digest)
    assert delete.calls[0].request.url.params["id"] == f"eq.{did}"


@respx.mock
def test_get_by_date_loads_entries_in_order(repos):
    did = str(uuid.uuid4())
    respx.get(f"{BASE}/digest_history").mock(
        return_value=httpx.Response(
            200,
            json=[
                {
                    "id": did,
                    "digest_date": "2026-12-07",
                    "total_papers": 3,
                    "selected_papers": 1,
                    "status": "sent",
                    "selection_strategy": "baseline/keyword-1",
                    "email_recipient": "r@example.com",
                    "sent_at": "2026-12-07T11:05:00+00:00",
                    "markdown_path": "data/digests/2026-12-07.md",
                    "created_at": "2026-12-07T11:00:00+00:00",
                }
            ],
        )
    )
    entries = respx.get(f"{BASE}/digest_papers").mock(
        return_value=httpx.Response(
            200, json=[{"position": 1, "score": 1.0, "matched_keywords": [], "papers": paper_row()}]
        )
    )
    digest = repos.digests.get_by_date(date(2026, 12, 7))
    assert digest.status is DigestStatus.SENT and digest.entries[0].paper.arxiv_id == "2612.00001"
    assert entries.calls[0].request.url.params["order"] == "position.asc"


@respx.mock
def test_delivery_update(repos):
    route = respx.patch(f"{BASE}/digest_deliveries").mock(return_value=httpx.Response(204))
    d = Delivery(
        id=uuid.uuid4(),
        digest_id=uuid.uuid4(),
        provider="resend",
        recipient="r@x.com",
        status="sent",
        provider_message_id="m1",
        completed_at=datetime(2026, 12, 7, tzinfo=UTC),
    )
    repos.digests.update_delivery(d)
    assert body(route.calls[0])["provider_message_id"] == "m1"


@respx.mock
def test_feedback_insert_and_hash_lookup(repos):
    insert = respx.post(f"{BASE}/paper_feedback").mock(return_value=httpx.Response(201))
    lookup = respx.get(f"{BASE}/paper_feedback").mock(
        return_value=httpx.Response(200, json=[{"import_hash": "h1"}])
    )
    assert repos.feedback.existing_hashes(["h1", "h2"]) == {"h1"}
    assert lookup.calls[0].request.url.params["import_hash"] == "in.(h1,h2)"
    n = repos.feedback.insert_many(
        [Feedback(paper_id=uuid.uuid4(), is_relevant=True, reason="good", import_hash="h2")]
    )
    assert n == 1 and body(insert.calls[0])[0]["source"] == "manual"


@respx.mock
def test_profile_activation_sequence(repos):
    pid = str(uuid.uuid4())
    insert = respx.post(f"{BASE}/interest_profiles").mock(
        return_value=httpx.Response(201, json=[{"id": pid}])
    )
    patch = respx.patch(f"{BASE}/interest_profiles").mock(return_value=httpx.Response(204))
    repos.profiles.activate_new_version(
        InterestProfile(name="default", content="x", content_hash="h", version=2)
    )
    assert body(insert.calls[0])["is_active"] is False
    assert body(patch.calls[0]) == {"is_active": False}
    assert body(patch.calls[1]) == {"is_active": True}
    assert patch.calls[1].request.url.params["id"] == f"eq.{pid}"


def test_row_roundtrip():
    p = make_paper(id=uuid.uuid4(), doi="10.1/x", collected_at=datetime(2026, 12, 7, tzinfo=UTC))
    row = paper_to_row(p) | {"id": str(p.id)}
    assert row_to_paper(row) == p


@respx.mock
def test_ping_permission_denied_points_to_grants_migration(repos):
    respx.get(f"{BASE}/schema_migrations").mock(
        return_value=httpx.Response(
            401, json={"code": "42501", "message": "permission denied for table schema_migrations"}
        )
    )
    with pytest.raises(RepositoryError, match="002_service_role_grants"):
        repos.ping()


@respx.mock
def test_upsert_never_sends_null_collected_at(repos):
    route = respx.post(f"{BASE}/papers").mock(return_value=httpx.Response(201))
    repos.papers.upsert([make_paper(collected_at=None)])
    assert body(route.calls[0])[0]["collected_at"] is not None
