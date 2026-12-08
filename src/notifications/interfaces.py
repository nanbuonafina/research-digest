"""E-mail provider contract.

Any provider (Resend today; SMTP, SES, Postmark... later) implements
``EmailProvider``. ``send`` must either return a ``SendResult`` carrying the
provider's message id — meaning the provider *accepted* the message — or raise
``EmailDeliveryError``. Callers only mark a digest as sent after a result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class EmailMessage:
    sender: str
    to: tuple[str, ...]
    subject: str
    html: str
    text: str | None = None
    idempotency_key: str | None = None
    tags: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class SendResult:
    provider: str
    message_id: str


class EmailProvider(Protocol):
    name: str

    def send(self, message: EmailMessage) -> SendResult: ...
