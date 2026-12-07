"""Research Digest command-line interface.

    python -m src.main collect            [--days N | --since YYYY-MM-DD [--until D]] [--dry-run]
    python -m src.main generate-digest    [--date YYYY-MM-DD] [--regenerate]
    python -m src.main send-digest        [--date YYYY-MM-DD] [--force]
    python -m src.main daily              [--trigger scheduled]
    python -m src.main status
    python -m src.main check
    python -m src.main profile-sync
    python -m src.main feedback-import    [--file CSV] [--dry-run] [--fetch-missing]
    python -m src.main feedback-template  [--date YYYY-MM-DD]

Exit codes: 0 success, 1 failure, 2 configuration error.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from src.core.config import Settings, get_settings
from src.core.exceptions import ConfigurationError, ResearchDigestError
from src.core.logging import configure_logging, get_logger, new_run_id, set_run_id

log = get_logger("src.main")

EXIT_OK, EXIT_FAILURE, EXIT_CONFIG = 0, 1, 2


def _date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m src.main", description="Research Digest V1")
    parser.add_argument(
        "--trigger",
        default="manual",
        choices=["manual", "scheduled"],
        help="who started this execution (recorded in collection_runs)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("collect", help="collect papers from arXiv into Supabase")
    window = p.add_mutually_exclusive_group()
    window.add_argument("--days", type=int, help="historical collection of the last N days")
    window.add_argument("--since", type=_date, help="historical collection from this date")
    p.add_argument("--until", type=_date, help="end date for --since (default: now)")
    p.add_argument("--ids", nargs="+", help="collect specific arXiv ids")
    p.add_argument("--dry-run", action="store_true", help="fetch and normalize only; no database")

    p = sub.add_parser("generate-digest", help="select papers and write the Markdown/HTML digest")
    p.add_argument("--date", type=_date, help="digest date (default: today in APP_TIMEZONE)")
    p.add_argument(
        "--regenerate", action="store_true", help="replace an unsent digest for the date"
    )

    p = sub.add_parser("send-digest", help="e-mail the digest of a date")
    p.add_argument("--date", type=_date, help="digest date (default: today)")
    p.add_argument("--force", action="store_true", help="resend even if already sent")

    sub.add_parser("daily", help="full pipeline: collect -> digest -> e-mail")
    sub.add_parser("status", help="show configuration, database and history status")
    sub.add_parser("check", help="validate configuration and connections (no writes)")
    sub.add_parser("profile-sync", help="store a new interest-profile version if it changed")

    p = sub.add_parser("feedback-import", help="import manual feedback CSV")
    p.add_argument("--file", default="data/labeled_papers.csv")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--fetch-missing",
        action="store_true",
        help="collect from arXiv papers that are not yet in the database",
    )

    p = sub.add_parser("feedback-template", help="write a labeling CSV with a digest's papers")
    p.add_argument("--date", type=_date, help="digest date (default: today)")
    p.add_argument("--output", help="output CSV (default: data/labeling/<date>.csv)")
    return parser


# --------------------------------------------------------------------------
# command handlers
# --------------------------------------------------------------------------


def _context(settings: Settings, args: argparse.Namespace):
    from src.workflows.context import build_context

    return build_context(settings, trigger=args.trigger)


def cmd_collect(settings: Settings, args: argparse.Namespace) -> int:
    from src.collectors.schemas import QueryMode
    from src.workflows.collect import CollectOptions, collect
    from src.workflows.context import AppContext, arxiv_client_factory

    opts = CollectOptions(dry_run=args.dry_run)
    if args.ids:
        opts.mode, opts.ids = QueryMode.IDS, args.ids
    elif args.days or args.since:
        opts.mode = QueryMode.HISTORICAL
        tz = settings.tz
        if args.days:
            opts.since = datetime.now(UTC) - timedelta(days=args.days)
        else:
            opts.since = datetime.combine(args.since, time.min, tzinfo=tz)
        if args.until:
            opts.until = datetime.combine(args.until, time.max, tzinfo=tz)
    elif args.until:
        raise ConfigurationError("--until requires --since")

    if args.dry_run:
        # Dry-run: fetch + normalize only, no database and no e-mail needed.
        ctx = AppContext(
            settings=settings,
            repos=None,  # type: ignore[arg-type]
            source_factory=arxiv_client_factory(settings),
            email_provider_factory=lambda: None,  # type: ignore[arg-type,return-value]
            trigger=args.trigger,
        )
    else:
        ctx = _context(settings, args)
    run = collect(ctx, opts)
    s = run.stats
    print(
        f"Collection {run.status.value}: found={s.papers_found} inserted={s.papers_inserted} "
        f"updated={s.papers_updated} unchanged={s.papers_unchanged} "
        f"duplicates={s.duplicates_in_batch} invalid={s.invalid_entries} pages={s.pages_fetched}"
    )
    return EXIT_OK if run.status.value == "success" else EXIT_FAILURE


def cmd_generate(settings: Settings, args: argparse.Namespace) -> int:
    from src.workflows.digest import generate_digest

    outcome = generate_digest(_context(settings, args), args.date, regenerate=args.regenerate)
    d = outcome.digest
    where = f" -> {outcome.markdown_path}" if outcome.markdown_path else ""
    print(
        f"Digest {d.digest_date}: {'created' if outcome.created else 'already existed'}, "
        f"status={d.status.value}, selected={d.selected_papers}/{d.total_papers}{where}"
    )
    return EXIT_OK


def cmd_send(settings: Settings, args: argparse.Namespace) -> int:
    from src.workflows.digest import send_digest

    settings.require_email()
    outcome = send_digest(_context(settings, args), args.date, force=args.force)
    msg = {
        "sent": f"sent (provider message id: {outcome.message_id})",
        "already_sent": f"already sent at {outcome.digest.sent_at}; use --force to resend",
        "empty_not_sent": "empty digest not sent (DIGEST_SEND_EMPTY=false)",
    }[outcome.action]
    print(f"Digest {outcome.digest.digest_date}: {msg}")
    return EXIT_OK


def cmd_daily(settings: Settings, args: argparse.Namespace) -> int:
    from src.workflows.daily_pipeline import run_daily

    settings.require_email()
    report = run_daily(_context(settings, args))
    for step in report.steps:
        print(f"  [{step.status:^7}] {step.name:<16} {step.detail}")
    print(f"Daily pipeline {'OK' if report.ok else 'FAILED'} in {report.duration_s}s")
    return EXIT_OK if report.ok else EXIT_FAILURE


def cmd_status(settings: Settings, args: argparse.Namespace) -> int:
    from src.workflows.status import status_lines

    print("\n".join(status_lines(_context(settings, args))))
    return EXIT_OK


def cmd_check(settings: Settings, args: argparse.Namespace) -> int:
    from src.collectors.arxiv_collector import ArxivClient
    from src.collectors.schemas import ArxivQuery, QueryMode

    ok = True
    print("Configuration: OK")
    problems = settings.supabase_problems()
    if problems:
        ok = False
        print(f"Supabase: NOT configured — {'; '.join(problems)}")
    else:
        try:
            _context(settings, args).repos.ping()
            print("Supabase: reachable, migrations applied")
        except ResearchDigestError as exc:
            ok = False
            print(f"Supabase: ERROR — {exc}")
    problems = settings.email_problems()
    print(
        "E-mail: configured" if not problems else f"E-mail: NOT configured — {'; '.join(problems)}"
    )
    ok = ok and not problems
    try:
        with ArxivClient(
            base_url=settings.arxiv_base_url,
            max_retries=1,
            request_delay=settings.arxiv_request_delay_seconds,
        ) as client:
            page = client.fetch_page(
                ArxivQuery(
                    categories=tuple(settings.arxiv_categories[:1]), mode=QueryMode.INCREMENTAL
                ),
                0,
                1,
            )
        print(
            f"arXiv API: reachable ({page.total_results} results in {settings.arxiv_categories[0]})"
        )
    except ResearchDigestError as exc:
        ok = False
        print(f"arXiv API: ERROR — {exc}")
    return EXIT_OK if ok else EXIT_FAILURE


def cmd_profile_sync(settings: Settings, args: argparse.Namespace) -> int:
    from src.profiles.service import sync_profile

    result = sync_profile(_context(settings, args).repos.profiles, settings.profile_file)
    print(
        f"Interest profile v{result.profile.version} "
        f"{'stored (content changed)' if result.created else 'unchanged'}"
    )
    return EXIT_OK


def cmd_feedback_import(settings: Settings, args: argparse.Namespace) -> int:
    from src.feedback.importer import import_feedback
    from src.workflows.collect import fetch_ids

    ctx = _context(settings, args)
    report = import_feedback(
        settings.resolve_path(Path(args.file)),
        papers=ctx.repos.papers,
        feedback=ctx.repos.feedback,
        dry_run=args.dry_run,
        fetch_missing=(lambda ids: fetch_ids(ctx, ids)) if args.fetch_missing else None,
    )
    print("Feedback import report" + (" (dry run)" if args.dry_run else ""))
    print("\n".join(report.lines()))
    log.info(
        "feedback import finished",
        extra={
            "imported": report.imported,
            "invalid": len(report.invalid),
            "not_found": len(report.not_found),
        },
    )
    return EXIT_OK if not report.invalid else EXIT_FAILURE


def cmd_feedback_template(settings: Settings, args: argparse.Namespace) -> int:
    from src.feedback.importer import write_labeling_template

    ctx = _context(settings, args)
    digest_date = args.date or ctx.local_today()
    digest = ctx.repos.digests.get_by_date(digest_date)
    if digest is None:
        raise ResearchDigestError(f"no digest for {digest_date}")
    output = settings.resolve_path(Path(args.output or f"data/labeling/{digest_date}.csv"))
    ids = [e.paper.arxiv_id for e in digest.entries]
    write_labeling_template(output, ids, rows=max(20, len(ids)))
    print(f"Labeling template with {len(ids)} papers written to {output}")
    return EXIT_OK


HANDLERS = {
    "collect": cmd_collect,
    "generate-digest": cmd_generate,
    "send-digest": cmd_send,
    "daily": cmd_daily,
    "status": cmd_status,
    "check": cmd_check,
    "profile-sync": cmd_profile_sync,
    "feedback-import": cmd_feedback_import,
    "feedback-template": cmd_feedback_template,
}


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    set_run_id(new_run_id())
    try:
        settings = get_settings()
    except ConfigurationError as exc:
        configure_logging("INFO")
        log.error("configuration error", extra={"error": str(exc)})
        return EXIT_CONFIG
    configure_logging(settings.log_level, settings.logs_dir)
    log.info("command started", extra={"command": args.command, "trigger": args.trigger})
    try:
        code = HANDLERS[args.command](settings, args)
    except ConfigurationError as exc:
        log.error("configuration error", extra={"error": str(exc)})
        code = EXIT_CONFIG
    except ResearchDigestError as exc:
        log.error(
            "command failed",
            extra={"command": args.command, "error": f"{type(exc).__name__}: {exc}"},
        )
        code = EXIT_FAILURE
    except Exception:
        log.exception("unexpected error", extra={"command": args.command})
        code = EXIT_FAILURE
    log.info("command finished", extra={"command": args.command, "exit_code": code})
    return code


if __name__ == "__main__":
    sys.exit(main())
