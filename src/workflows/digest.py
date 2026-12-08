"""Digest generation and delivery workflows.

Invariants:
* At most one digest per local date (``digest_history.digest_date`` is unique);
  re-running generation for a date returns the existing digest.
* A digest is marked ``sent`` only after the provider returned a message id.
* A ``sent`` digest is never re-sent automatically; ``force=True`` (manual
  ``send-digest --force``) is required.
* Every delivery attempt is recorded in ``digest_deliveries``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from src.core.config import PROJECT_ROOT
from src.core.exceptions import ResearchDigestError
from src.core.logging import get_logger
from src.digest.generator import RenderedDigest, unique_path
from src.domain.models import Delivery, DeliveryStatus, Digest, DigestStatus
from src.notifications.interfaces import EmailMessage
from src.selection.interfaces import SelectionCriteria
from src.workflows.context import AppContext

log = get_logger(__name__)

CANDIDATE_LIMIT = 5000


class DigestAlreadySentError(ResearchDigestError):
    pass


class DigestNotFoundError(ResearchDigestError):
    pass


@dataclass
class GenerateOutcome:
    digest: Digest
    created: bool
    markdown_path: Path | None = None
    html_path: Path | None = None


@dataclass
class SendOutcome:
    digest: Digest
    action: str  # sent | already_sent | empty_not_sent
    message_id: str | None = None


def _published_since(ctx: AppContext, digest_date: date) -> datetime:
    tz = ctx.settings.tz
    start_day = digest_date - timedelta(days=ctx.settings.digest_lookback_days)
    return datetime.combine(start_day, time.min, tzinfo=tz)


def _profile_text(ctx: AppContext) -> str | None:
    path = ctx.settings.profile_file
    return path.read_text(encoding="utf-8") if path.is_file() else None


def _relative(path: Path) -> str:
    try:
        return path.relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


def render(ctx: AppContext, digest: Digest) -> RenderedDigest:
    assert ctx.renderer is not None
    return ctx.renderer.render(digest, digest.created_at or ctx.now())


def generate_digest(
    ctx: AppContext, digest_date: date | None = None, *, regenerate: bool = False
) -> GenerateOutcome:
    settings = ctx.settings
    digest_date = digest_date or ctx.local_today()

    existing = ctx.repos.digests.get_by_date(digest_date)
    if existing is not None:
        if not regenerate:
            log.info(
                "digest already exists for date; not generating a duplicate",
                extra={"digest_date": digest_date.isoformat(), "status": existing.status.value},
            )
            return GenerateOutcome(digest=existing, created=False)
        if existing.status in (DigestStatus.SENT, DigestStatus.SENDING):
            raise DigestAlreadySentError(
                f"digest for {digest_date} is '{existing.status.value}'; it cannot be regenerated"
            )
        assert existing.id is not None
        ctx.repos.digests.delete(existing.id)
        log.info(
            "previous unsent digest deleted for regeneration",
            extra={"digest_date": digest_date.isoformat()},
        )

    categories = settings.effective_selection_categories
    since = _published_since(ctx, digest_date)
    candidates = ctx.repos.papers.find_unsent_candidates(
        published_since=since, categories=categories, limit=CANDIDATE_LIMIT
    )
    criteria = SelectionCriteria(
        categories=tuple(categories),
        published_since=since,
        max_papers=settings.digest_max_papers,
        keywords=tuple(settings.selection_keywords),
        keyword_mode=settings.selection_keyword_mode,
        profile_text=_profile_text(ctx),
    )
    result = ctx.selection_engine.select(candidates, criteria)
    status = DigestStatus.GENERATED
    if not result.entries and not settings.digest_send_empty:
        status = DigestStatus.EMPTY

    digest = Digest(
        digest_date=digest_date,
        total_papers=len(candidates),
        selected_papers=len(result.entries),
        status=status,
        selection_strategy=result.strategy,
        entries=result.entries,
        created_at=ctx.now(),
    )
    md_path = unique_path(settings.digest_dir, digest_date.isoformat(), ".md")
    digest.markdown_path = _relative(md_path)

    digest = ctx.repos.digests.create(digest)
    rendered = render(ctx, digest)
    md_path.write_text(rendered.markdown, encoding="utf-8")
    html_path = md_path.with_suffix(".html")
    html_path.write_text(rendered.html, encoding="utf-8")

    log.info(
        "digest generated",
        extra={
            "digest_date": digest_date.isoformat(),
            "candidates": len(candidates),
            "selected": len(result.entries),
            "status": status.value,
            "strategy": result.strategy,
            "filtered_out": result.filtered_out,
            "markdown_path": digest.markdown_path,
        },
    )
    return GenerateOutcome(digest=digest, created=True, markdown_path=md_path, html_path=html_path)


def send_digest(
    ctx: AppContext, digest_date: date | None = None, *, force: bool = False
) -> SendOutcome:
    settings = ctx.settings
    digest_date = digest_date or ctx.local_today()
    digest = ctx.repos.digests.get_by_date(digest_date)
    if digest is None or digest.id is None:
        raise DigestNotFoundError(
            f"no digest generated for {digest_date}; run generate-digest first"
        )

    if digest.status is DigestStatus.SENT and not force:
        log.info(
            "digest already sent; skipping (use --force to resend)",
            extra={"digest_date": digest_date.isoformat(), "sent_at": str(digest.sent_at)},
        )
        return SendOutcome(digest=digest, action="already_sent")
    if digest.status is DigestStatus.EMPTY and not (force or settings.digest_send_empty):
        log.info(
            "digest is empty and DIGEST_SEND_EMPTY=false; not sending",
            extra={"digest_date": digest_date.isoformat()},
        )
        return SendOutcome(digest=digest, action="empty_not_sent")

    provider = ctx.email_provider_factory()
    recipients = tuple(settings.email_to)
    recipient_str = ", ".join(recipients)

    previous = ctx.repos.digests.deliveries(digest.id)
    successful = sum(1 for d in previous if d.status is DeliveryStatus.SENT)
    # Same key for retries of the same logical send (provider dedups);
    # a forced resend after a success gets a new key.
    idempotency_key = f"research-digest-{digest.id}-{successful}"

    rendered = render(ctx, digest)
    message = EmailMessage(
        sender=settings.email_from,
        to=recipients,
        subject=rendered.subject,
        html=rendered.html,
        text=rendered.text,
        idempotency_key=idempotency_key,
        tags={"app": "research-digest", "digest_date": digest_date.isoformat()},
    )

    previous_status = digest.status
    ctx.repos.digests.update_status(digest.id, DigestStatus.SENDING)
    delivery = ctx.repos.digests.create_delivery(
        Delivery(
            digest_id=digest.id,
            provider=provider.name,
            recipient=recipient_str,
            attempted_at=ctx.now(),
        )
    )
    try:
        result = provider.send(message)
    except Exception as exc:  # provider error or unexpected failure: record it, re-raise
        delivery.status = DeliveryStatus.FAILED
        delivery.error_message = str(exc)
        delivery.completed_at = ctx.now()
        ctx.repos.digests.update_delivery(delivery)
        # A failed forced resend must not hide the earlier successful send.
        new_status = (
            DigestStatus.SENT if previous_status is DigestStatus.SENT else DigestStatus.FAILED
        )
        ctx.repos.digests.update_status(digest.id, new_status)
        log.error(
            "digest delivery failed",
            extra={"digest_date": digest_date.isoformat(), "error": str(exc)},
        )
        raise

    sent_at = ctx.now()
    delivery.status = DeliveryStatus.SENT
    delivery.provider_message_id = result.message_id
    delivery.completed_at = sent_at
    ctx.repos.digests.update_delivery(delivery)
    ctx.repos.digests.update_status(
        digest.id, DigestStatus.SENT, sent_at=sent_at, email_recipient=recipient_str
    )
    digest = digest.model_copy(
        update={"status": DigestStatus.SENT, "sent_at": sent_at, "email_recipient": recipient_str}
    )
    log.info(
        "digest sent",
        extra={
            "digest_date": digest_date.isoformat(),
            "provider": result.provider,
            "message_id": result.message_id,
            "papers": digest.selected_papers,
            "recipients": len(recipients),
            "forced": force,
        },
    )
    return SendOutcome(digest=digest, action="sent", message_id=result.message_id)
