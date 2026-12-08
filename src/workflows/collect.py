"""Collection workflow: arXiv -> normalize -> dedupe -> Supabase, recorded in
``collection_runs``.

Window strategy (incremental mode):
    start = (window_end of the last *successful* incremental run) - ARXIV_OVERLAP_HOURS
            or now - ARXIV_LOOKBACK_DAYS on the very first run
    end   = now
Because the start is anchored on the last *successful* run, a failed or partial
run never moves the window forward: the next run re-covers the gap. The
overlap absorbs arXiv indexing delays. Duplicates produced by the overlap are
harmless (dedup + upsert by arxiv_id).
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from src.collectors.schemas import ArxivQuery, QueryMode
from src.core.exceptions import ResearchDigestError
from src.core.logging import get_logger, get_run_id
from src.domain.models import CollectionRun, CollectionStats, RunStatus
from src.processors.deduplicator import classify_against_existing, dedupe_batch
from src.processors.normalizer import normalize_entries
from src.workflows.context import AppContext

log = get_logger(__name__)

ID_BATCH = 100  # ids per arXiv id_list request


@dataclass
class CollectOptions:
    mode: QueryMode = QueryMode.INCREMENTAL
    since: datetime | None = None
    until: datetime | None = None
    ids: Sequence[str] = ()
    dry_run: bool = False


def compute_window(ctx: AppContext, opts: CollectOptions) -> tuple[datetime | None, datetime]:
    now = ctx.now()
    if opts.mode is QueryMode.IDS:
        return None, now
    if opts.since is not None:
        return opts.since, opts.until or now
    settings = ctx.settings
    last = None if opts.dry_run else ctx.repos.runs.last_successful()
    if last is not None and last.window_end is not None:
        start = last.window_end - timedelta(hours=settings.arxiv_overlap_hours)
    else:
        start = now - timedelta(days=settings.arxiv_lookback_days)
    return start, now


def collect(ctx: AppContext, opts: CollectOptions | None = None) -> CollectionRun:
    opts = opts or CollectOptions()
    settings = ctx.settings
    window_start, window_end = compute_window(ctx, opts)
    query = ArxivQuery(
        categories=tuple(settings.arxiv_categories),
        keywords=tuple(settings.arxiv_keywords),
        mode=opts.mode,
        window_start=window_start,
        window_end=window_end,
        ids=tuple(opts.ids),
    )
    run = CollectionRun(
        started_at=ctx.now(),
        trigger=ctx.trigger,
        mode=opts.mode.value,
        window_start=window_start,
        window_end=window_end,
        categories=list(query.categories),
        keywords=list(query.keywords),
        run_id=get_run_id(),
    )
    if not opts.dry_run:
        run = ctx.repos.runs.start(run)
    log.info(
        "collection started",
        extra={
            "mode": opts.mode.value,
            "window_start": window_start.isoformat() if window_start else None,
            "window_end": window_end.isoformat(),
            "categories": len(query.categories),
            "keywords": len(query.keywords),
            "dry_run": opts.dry_run,
        },
    )
    t0 = time.monotonic()
    stats = CollectionStats()
    try:
        with ctx.source_factory() as source:
            fetched = source.fetch(query)
        stats.pages_fetched = fetched.pages_fetched
        stats.papers_found = len(fetched.entries)

        normalized = normalize_entries(fetched.entries, collected_at=ctx.now())
        stats.invalid_entries = normalized.invalid
        unique, stats.duplicates_in_batch = dedupe_batch(normalized.papers)

        if opts.dry_run:
            stats.papers_inserted = len(unique)
        else:
            existing = ctx.repos.papers.get_existing([p.arxiv_id for p in unique])
            changes = classify_against_existing(unique, existing)
            if changes.to_write:
                ctx.repos.papers.upsert(changes.to_write)
            stats.papers_inserted = len(changes.new)
            stats.papers_updated = len(changes.updated)
            stats.papers_unchanged = len(changes.unchanged)

        run.stats = stats
        run.status = RunStatus.PARTIAL if fetched.truncated else RunStatus.SUCCESS
        if fetched.truncated:
            run.error_message = (
                "result cap ARXIV_MAX_TOTAL_RESULTS reached; window not fully covered"
            )
    except Exception as exc:
        run.stats = stats
        run.status = RunStatus.FAILED
        run.error_message = f"{type(exc).__name__}: {exc}"
        log.error("collection failed", extra={"error": run.error_message})
        raise
    finally:
        run.finished_at = ctx.now()
        if not opts.dry_run and run.id is not None:
            try:
                ctx.repos.runs.finish(run)
            except ResearchDigestError:
                log.exception("could not record collection run result")
        log.info(
            "collection finished",
            extra={
                "status": run.status.value,
                "papers_found": stats.papers_found,
                "papers_inserted": stats.papers_inserted,
                "papers_updated": stats.papers_updated,
                "papers_unchanged": stats.papers_unchanged,
                "duplicates": stats.duplicates_in_batch,
                "invalid": stats.invalid_entries,
                "pages": stats.pages_fetched,
                "duration_s": round(time.monotonic() - t0, 2),
            },
        )
    return run


def fetch_ids(ctx: AppContext, ids: Sequence[str]) -> int:
    """Collect specific papers (used by the feedback importer). Returns papers stored."""
    stored = 0
    unique = sorted(set(ids))
    for start in range(0, len(unique), ID_BATCH):
        run = collect(ctx, CollectOptions(mode=QueryMode.IDS, ids=unique[start : start + ID_BATCH]))
        s = run.stats
        stored += s.papers_inserted + s.papers_updated + s.papers_unchanged
    return stored
