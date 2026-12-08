"""Collection, digest generation and delivery workflows (in-memory repositories)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from src.collectors.schemas import QueryMode
from src.core.exceptions import CollectorError, EmailDeliveryError, RepositoryError
from src.domain.models import DeliveryStatus, DigestStatus, RunStatus
from src.workflows.collect import CollectOptions, collect, compute_window, fetch_ids
from src.workflows.digest import (
    DigestAlreadySentError,
    DigestNotFoundError,
    generate_digest,
    send_digest,
)
from tests.conftest import entries, make_settings
from tests.fakes import FakeEmailProvider, arxiv_unavailable
from tests.fixtures.atom import EntrySpec

TODAY = date(2026, 12, 7)


# -- collection ----------------------------------------------------------------


def test_first_collection_uses_lookback_window(ctx, clock):
    start, end = compute_window(ctx, CollectOptions())
    assert end == clock() and start == clock() - timedelta(days=3)


def test_incremental_window_overlaps_last_successful_run(ctx, clock):
    collect(ctx)
    clock.advance(days=1)
    start, end = compute_window(ctx, CollectOptions())
    assert start == clock() - timedelta(days=1) - timedelta(hours=96)
    assert end == clock()


def test_failed_run_does_not_advance_window(ctx, clock, source):
    collect(ctx)
    first_end = clock()
    clock.advance(days=1)
    source.error = arxiv_unavailable()
    with pytest.raises(CollectorError):
        collect(ctx)
    clock.advance(days=1)
    start, _ = compute_window(ctx, CollectOptions())
    assert start == first_end - timedelta(hours=96)


def test_collect_persists_and_records_run(ctx, repos):
    run = collect(ctx)
    assert run.status is RunStatus.SUCCESS
    assert run.stats.papers_found == 3 and run.stats.papers_inserted == 3
    assert repos.papers.count() == 3
    stored = repos.store.runs[run.id]
    assert stored.status is RunStatus.SUCCESS and stored.finished_at is not None
    assert stored.stats.papers_inserted == 3 and stored.trigger == "manual"


def test_second_collection_does_not_duplicate(ctx, repos, clock):
    collect(ctx)
    clock.advance(hours=1)
    run = collect(ctx)
    assert run.stats.papers_inserted == 0 and run.stats.papers_unchanged == 3
    assert repos.papers.count() == 3
    assert repos.store.upsert_calls == 1  # nothing written the second time


def test_new_version_updates_paper_and_preserves_identity(ctx, repos, source, clock):
    collect(ctx)
    original_id = repos.store.papers["2612.00001"].id
    source.entries = entries(
        EntrySpec(
            arxiv_id="2612.00001",
            version=2,
            published="2026-12-04T10:00:00Z",
            updated="2026-12-06T10:00:00Z",
            title="A Benchmark for Multi-Agent Coordination (v2)",
        )
    )
    run = collect(ctx)
    assert run.stats.papers_updated == 1 and run.stats.papers_inserted == 0
    paper = repos.store.papers["2612.00001"]
    assert paper.version == 2 and paper.id == original_id
    assert paper.title.endswith("(v2)")


def test_duplicates_within_batch_are_counted(ctx, source):
    source.entries = source.entries + source.entries[:1]
    run = collect(ctx)
    assert run.stats.duplicates_in_batch == 1 and run.stats.papers_inserted == 3


def test_collection_failure_is_recorded_and_reraised(ctx, repos, source):
    source.error = arxiv_unavailable()
    with pytest.raises(CollectorError):
        collect(ctx)
    (run,) = repos.store.runs.values()
    assert run.status is RunStatus.FAILED
    assert "arXiv API unavailable" in run.error_message
    assert run.finished_at is not None
    assert repos.runs.last_successful() is None


def test_database_failure_during_persist_marks_run_failed(ctx, repos):
    repos.store.failures["papers.upsert"] = RepositoryError("papers.upsert failed (503)")
    with pytest.raises(RepositoryError):
        collect(ctx)
    (run,) = repos.store.runs.values()
    assert run.status is RunStatus.FAILED and "papers.upsert" in run.error_message


def test_truncated_fetch_is_partial(ctx, repos, source):
    source.truncated = True
    run = collect(ctx)
    assert run.status is RunStatus.PARTIAL
    assert repos.runs.last_successful() is None  # window will be re-covered


def test_historical_mode(ctx, source):
    since = datetime(2026, 11, 1, tzinfo=UTC)
    collect(ctx, CollectOptions(mode=QueryMode.HISTORICAL, since=since))
    q = source.queries[-1]
    assert q.mode is QueryMode.HISTORICAL and q.window_start == since


def test_dry_run_touches_no_repository(settings, source, clock):
    from src.workflows.context import AppContext

    dry = AppContext(
        settings=settings,
        repos=None,
        source_factory=lambda: source,
        email_provider_factory=lambda: None,
        now=clock,
    )
    run = collect(dry, CollectOptions(dry_run=True))
    assert run.status is RunStatus.SUCCESS and run.id is None


def test_fetch_ids_batches(ctx, source):
    stored = fetch_ids(ctx, ["2612.00001", "2612.00003"])
    assert stored == 2
    assert source.queries[-1].mode is QueryMode.IDS


# -- digest generation -------------------------------------------------------------


def test_generate_digest_selects_and_writes_files(ctx, repos, settings):
    collect(ctx)
    outcome = generate_digest(ctx)
    d = outcome.digest
    assert outcome.created and d.digest_date == TODAY
    assert d.status is DigestStatus.GENERATED
    # cs.CV-only paper is in the default categories too; keyword 'benchmark'/'agent' boosts #1
    assert d.entries[0].paper.arxiv_id == "2612.00001"
    assert d.total_papers == 3 and d.selected_papers == 3
    assert outcome.markdown_path == settings.digest_dir / "2026-12-07.md"
    assert outcome.markdown_path.read_text(encoding="utf-8").startswith(
        "# Research Digest — 07/12/2026"
    )
    assert outcome.html_path.exists()
    assert repos.store.digests[TODAY].markdown_path.endswith("2026-12-07.md")


def test_generate_twice_same_day_does_not_duplicate(ctx, repos, settings):
    collect(ctx)
    generate_digest(ctx)
    again = generate_digest(ctx)
    assert not again.created
    assert len(repos.store.digests) == 1
    assert sorted(p.name for p in settings.digest_dir.iterdir()) == [
        "2026-12-07.html",
        "2026-12-07.md",
    ]


def test_regenerate_unsent_digest_keeps_old_file(ctx, repos, settings):
    collect(ctx)
    generate_digest(ctx)
    outcome = generate_digest(ctx, regenerate=True)
    assert outcome.created and outcome.markdown_path.name == "2026-12-07-2.md"
    assert (settings.digest_dir / "2026-12-07.md").exists()
    assert len(repos.store.digests) == 1


def test_regenerate_sent_digest_is_refused(ctx):
    collect(ctx)
    generate_digest(ctx)
    send_digest(ctx)
    with pytest.raises(DigestAlreadySentError):
        generate_digest(ctx, regenerate=True)


def test_max_papers_respected(ctx, repos, tmp_path):
    ctx.settings = make_settings(tmp_path, digest_max_papers=2)
    collect(ctx)
    assert generate_digest(ctx).digest.selected_papers == 2


def test_category_selection_from_settings(ctx, tmp_path):
    ctx.settings = make_settings(tmp_path, selection_categories="cs.SE")
    collect(ctx)
    d = generate_digest(ctx).digest
    assert [e.paper.arxiv_id for e in d.entries] == ["2612.00003"]


def test_empty_digest_is_recorded_but_not_sent(ctx, repos, email):
    outcome = generate_digest(ctx)  # nothing collected
    assert outcome.digest.status is DigestStatus.EMPTY
    assert outcome.digest.selected_papers == 0
    result = send_digest(ctx)
    assert result.action == "empty_not_sent" and email.sent == []


def test_empty_digest_sent_when_configured(ctx, email, tmp_path):
    ctx.settings = make_settings(tmp_path, digest_send_empty=True)
    assert generate_digest(ctx).digest.status is DigestStatus.GENERATED
    assert send_digest(ctx).action == "sent"
    assert "nenhum paper novo" in email.sent[0].subject


def test_papers_already_sent_are_not_selected_again(ctx, clock):
    collect(ctx)
    generate_digest(ctx)
    send_digest(ctx)
    clock.advance(days=1)
    nxt = generate_digest(ctx)
    assert nxt.digest.selected_papers == 0 and nxt.digest.status is DigestStatus.EMPTY


def test_papers_of_unsent_digest_remain_eligible(ctx, clock, email):
    collect(ctx)
    generate_digest(ctx)  # never sent
    clock.advance(days=1)
    assert generate_digest(ctx).digest.selected_papers == 3


# -- delivery -------------------------------------------------------------------------


def test_send_success_records_history(ctx, repos, email, clock):
    collect(ctx)
    generate_digest(ctx)
    result = send_digest(ctx)
    assert result.action == "sent" and result.message_id == "msg-1"
    stored = repos.store.digests[TODAY]
    assert stored.status is DigestStatus.SENT and stored.sent_at == clock()
    assert stored.email_recipient == "reader@example.com"
    (delivery,) = repos.store.deliveries
    assert delivery.status is DeliveryStatus.SENT and delivery.provider_message_id == "msg-1"
    msg = email.sent[0]
    assert msg.to == ("reader@example.com",) and "3 papers" in msg.subject
    assert "https://arxiv.org/abs/2612.00001" in msg.html
    assert msg.idempotency_key.endswith("-0")


def test_send_is_not_repeated_automatically(ctx, email):
    collect(ctx)
    generate_digest(ctx)
    send_digest(ctx)
    again = send_digest(ctx)
    assert again.action == "already_sent" and len(email.sent) == 1


def test_forced_resend_uses_new_idempotency_key(ctx, repos, email):
    collect(ctx)
    generate_digest(ctx)
    send_digest(ctx)
    result = send_digest(ctx, force=True)
    assert result.action == "sent" and len(email.sent) == 2
    assert email.sent[1].idempotency_key.endswith("-1")
    assert len(repos.store.deliveries) == 2


def test_provider_failure_marks_failed_and_allows_retry(ctx, repos, settings, clock):
    failing = FakeEmailProvider(fail_times=1)
    ctx.email_provider_factory = lambda: failing
    collect(ctx)
    generate_digest(ctx)
    with pytest.raises(EmailDeliveryError):
        send_digest(ctx)
    stored = repos.store.digests[TODAY]
    assert stored.status is DigestStatus.FAILED and stored.sent_at is None
    assert repos.store.deliveries[0].status is DeliveryStatus.FAILED
    assert "provider down" in repos.store.deliveries[0].error_message
    # manual/next-run retry succeeds, with the same idempotency key (no prior success)
    result = send_digest(ctx)
    assert result.action == "sent"
    assert failing.sent[0].idempotency_key.endswith("-0")
    assert repos.store.digests[TODAY].status is DigestStatus.SENT


def test_failed_forced_resend_keeps_sent_status(ctx, repos, email):
    collect(ctx)
    generate_digest(ctx)
    send_digest(ctx)
    ctx.email_provider_factory = lambda: FakeEmailProvider(fail_times=5)
    with pytest.raises(EmailDeliveryError):
        send_digest(ctx, force=True)
    assert repos.store.digests[TODAY].status is DigestStatus.SENT


def test_not_marked_sent_if_provider_crashes_unexpectedly(ctx, repos):
    ctx.email_provider_factory = lambda: FakeEmailProvider(fail_times=1, error=RuntimeError("bug"))
    collect(ctx)
    generate_digest(ctx)
    with pytest.raises(RuntimeError):
        send_digest(ctx)
    assert repos.store.digests[TODAY].status is DigestStatus.FAILED


def test_send_without_digest(ctx):
    with pytest.raises(DigestNotFoundError):
        send_digest(ctx)


def test_send_specific_date(ctx, clock, email):
    collect(ctx)
    generate_digest(ctx)
    clock.advance(days=2)
    assert send_digest(ctx, TODAY).action == "sent"
