"""Resend (https://resend.com/docs/api-reference/emails/send-email) provider.

Uses the HTTP API directly through httpx (no SDK dependency). An
``Idempotency-Key`` header makes retries safe: Resend will not send the same
message twice for the same key (24h window).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

import httpx

from src.core.exceptions import EmailDeliveryError
from src.core.logging import get_logger
from src.notifications.interfaces import EmailMessage, SendResult

log = get_logger(__name__)

RESEND_API_URL = "https://api.resend.com/emails"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_TAG_RE = re.compile(r"[^A-Za-z0-9_\-]")


class ResendEmailProvider:
    name = "resend"

    def __init__(
        self,
        api_key: str,
        *,
        api_url: str = RESEND_API_URL,
        max_retries: int = 2,
        backoff_seconds: float = 2.0,
        timeout: float = 30.0,
        http_client: httpx.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if not api_key:
            raise ValueError("Resend API key is required")
        self._api_key = api_key
        self._url = api_url
        self._max_retries = max_retries
        self._backoff = backoff_seconds
        self._http = http_client or httpx.Client(timeout=timeout)
        self._sleep = sleep

    def _payload(self, message: EmailMessage) -> dict[str, object]:
        payload: dict[str, object] = {
            "from": message.sender,
            "to": list(message.to),
            "subject": message.subject,
            "html": message.html,
        }
        if message.text:
            payload["text"] = message.text
        if message.tags:
            payload["tags"] = [
                {"name": _TAG_RE.sub("_", k)[:256], "value": _TAG_RE.sub("_", v)[:256]}
                for k, v in message.tags.items()
            ]
        return payload

    def send(self, message: EmailMessage) -> SendResult:
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        if message.idempotency_key:
            headers["Idempotency-Key"] = message.idempotency_key[:256]
        payload = self._payload(message)

        last_error: EmailDeliveryError | None = None
        for attempt in range(self._max_retries + 1):
            try:
                response = self._http.post(self._url, json=payload, headers=headers)
            except httpx.TransportError as exc:
                last_error = EmailDeliveryError(
                    f"could not reach Resend: {type(exc).__name__}", retryable=True
                )
            else:
                if 200 <= response.status_code < 300:
                    message_id = _safe_json(response).get("id")
                    if not message_id:
                        raise EmailDeliveryError(
                            "Resend accepted the request but returned no message id",
                            status_code=response.status_code,
                        )
                    return SendResult(provider=self.name, message_id=str(message_id))
                error_text = _error_message(response)
                retryable = response.status_code in RETRYABLE_STATUS
                last_error = EmailDeliveryError(
                    f"Resend returned HTTP {response.status_code}: {error_text}",
                    retryable=retryable,
                    status_code=response.status_code,
                )
                if not retryable:
                    raise last_error
            log.warning(
                "e-mail send attempt failed",
                extra={"provider": self.name, "attempt": attempt + 1, "error": str(last_error)},
            )
            if attempt < self._max_retries:
                self._sleep(self._backoff * (2**attempt))
        assert last_error is not None
        raise last_error


def _safe_json(response: httpx.Response) -> dict[str, object]:
    try:
        data = response.json()
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _error_message(response: httpx.Response) -> str:
    data = _safe_json(response)
    message = data.get("message") or data.get("name") or response.text[:200]
    return str(message)
