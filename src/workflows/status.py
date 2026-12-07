"""Read-only health/status report for the ``status`` command."""

from __future__ import annotations

from src.core.exceptions import ResearchDigestError
from src.workflows.context import AppContext


def _fmt(dt) -> str:  # datetime | None
    return dt.strftime("%Y-%m-%d %H:%M UTC") if dt else "-"


def status_lines(ctx: AppContext) -> list[str]:
    s = ctx.settings
    email_problems = s.email_problems()
    email_state = (
        "configured" if not email_problems else "NOT configured: " + "; ".join(email_problems)
    )
    lines = [
        "Research Digest — status",
        f"  environment       : {s.app_env} ({s.app_timezone})",
        f"  categories        : {', '.join(s.arxiv_categories)}",
        f"  collect keywords  : {', '.join(s.arxiv_keywords) or '(none)'}",
        f"  select keywords   : {', '.join(s.selection_keywords) or '(none)'} "
        f"[mode={s.selection_keyword_mode}]",
        f"  digest            : max {s.digest_max_papers} papers, send empty={s.digest_send_empty}",
        f"  e-mail            : {s.email_provider} ({email_state})",
    ]
    try:
        ctx.repos.ping()
        lines.append("  database          : reachable, schema OK")
    except ResearchDigestError as exc:
        lines.append(f"  database          : ERROR {exc}")
        return lines

    lines.append(f"  papers stored     : {ctx.repos.papers.count()}")
    lines.append(f"  feedback rows     : {ctx.repos.feedback.count()}")
    active = ctx.repos.profiles.get_active("default")
    lines.append(f"  interest profile  : {'v' + str(active.version) if active else 'not synced'}")

    lines.append("")
    lines.append("Recent collection runs:")
    runs = ctx.repos.runs.recent(5)
    if not runs:
        lines.append("  (none)")
    for r in runs:
        st = r.stats
        lines.append(
            f"  {_fmt(r.started_at)}  {r.status.value:<8} {r.mode:<11} "
            f"found={st.papers_found} new={st.papers_inserted} upd={st.papers_updated}"
            + (f"  error={r.error_message[:80]}" if r.error_message else "")
        )

    lines.append("")
    lines.append("Recent digests:")
    digests = ctx.repos.digests.recent(5)
    if not digests:
        lines.append("  (none)")
    for d in digests:
        lines.append(
            f"  {d.digest_date}  {d.status.value:<9} {d.selected_papers}/{d.total_papers} papers"
            f"  sent_at={_fmt(d.sent_at)}"
        )
    return lines
