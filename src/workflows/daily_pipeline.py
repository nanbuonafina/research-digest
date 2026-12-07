"""End-to-end daily pipeline.

1. Settings were loaded & validated by the CLI (Supabase + e-mail required).
2. Validate connections (database schema).
3. Sync the interest profile version.
4. Collect from arXiv (normalize, dedupe, persist) — recorded in collection_runs.
5. Select eligible papers, generate Markdown + HTML — recorded in digest_history.
6. Send the e-mail (once per day) — recorded in digest_deliveries.

A collection failure does not prevent the digest: papers already stored and
not yet sent are still worth delivering, and the next run re-covers the failed
window. The pipeline still reports failure (non-zero exit code) so the
scheduler/logs show it. Database or configuration failures abort the run.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from src.core.exceptions import ResearchDigestError
from src.core.logging import get_logger
from src.domain.models import RunStatus
from src.profiles.service import sync_profile
from src.workflows.collect import collect
from src.workflows.context import AppContext
from src.workflows.digest import generate_digest, send_digest

log = get_logger(__name__)


@dataclass
class StepResult:
    name: str
    status: str  # ok | failed | skipped | warning
    detail: str = ""


@dataclass
class DailyReport:
    steps: list[StepResult] = field(default_factory=list)
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return all(s.status in ("ok", "skipped", "warning") for s in self.steps)

    def add(self, name: str, status: str, detail: str = "") -> None:
        self.steps.append(StepResult(name, status, detail))
        level = log.error if status == "failed" else log.info
        level("pipeline step", extra={"step": name, "status": status, "detail": detail})


def run_daily(ctx: AppContext) -> DailyReport:
    report = DailyReport()
    t0 = time.monotonic()
    log.info("daily pipeline started", extra={"trigger": ctx.trigger})
    try:
        _run_steps(ctx, report)
    finally:
        report.duration_s = round(time.monotonic() - t0, 2)
        log.info(
            "daily pipeline finished",
            extra={
                "ok": report.ok,
                "duration_s": report.duration_s,
                "steps": {s.name: s.status for s in report.steps},
            },
        )
    return report


def _run_steps(ctx: AppContext, report: DailyReport) -> None:
    # -- connections ----------------------------------------------------------
    try:
        ctx.repos.ping()
        report.add("database", "ok")
    except ResearchDigestError as exc:
        report.add("database", "failed", str(exc))
        return

    # -- profile --------------------------------------------------------------
    try:
        result = sync_profile(ctx.repos.profiles, ctx.settings.profile_file)
        report.add(
            "profile", "ok", f"v{result.profile.version}{' (new)' if result.created else ''}"
        )
    except ResearchDigestError as exc:
        report.add("profile", "warning", str(exc))  # profile is informative in V1

    # -- collection -----------------------------------------------------------
    try:
        run = collect(ctx)
        s = run.stats
        detail = (
            f"found={s.papers_found} inserted={s.papers_inserted} "
            f"updated={s.papers_updated} unchanged={s.papers_unchanged} "
            f"duplicates={s.duplicates_in_batch}"
        )
        report.add("collect", "ok" if run.status is RunStatus.SUCCESS else "warning", detail)
    except Exception as exc:
        report.add("collect", "failed", f"{type(exc).__name__}: {exc}")

    # -- digest ---------------------------------------------------------------
    try:
        outcome = generate_digest(ctx)
        d = outcome.digest
        report.add(
            "generate_digest",
            "ok",
            f"{'created' if outcome.created else 'existing'} status={d.status.value} "
            f"selected={d.selected_papers}/{d.total_papers}",
        )
    except Exception as exc:
        report.add("generate_digest", "failed", f"{type(exc).__name__}: {exc}")
        return

    # -- delivery -------------------------------------------------------------
    try:
        sent = send_digest(ctx)
        detail = sent.action + (f" message_id={sent.message_id}" if sent.message_id else "")
        report.add("send_digest", "ok" if sent.action == "sent" else "skipped", detail)
    except Exception as exc:
        report.add("send_digest", "failed", f"{type(exc).__name__}: {exc}")
