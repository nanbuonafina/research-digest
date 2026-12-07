"""Resend provider (HTTP mocked with respx)."""

from __future__ import annotations

import json

import httpx
import pytest
import respx

from src.core.config import Settings
from src.core.exceptions import ConfigurationError, EmailDeliveryError
from src.notifications.factory import create_email_provider
from src.notifications.interfaces import EmailMessage
from src.notifications.resend_provider import RESEND_API_URL, ResendEmailProvider

MSG = EmailMessage(
    sender="Digest <digest@example.com>",
    to=("reader@example.com",),
    subject="Research Digest",
    html="<p>hi</p>",
    text="hi",
    idempotency_key="research-digest-abc-0",
    tags={"app": "research-digest", "digest_date": "2026-12-07"},
)


def provider(**kw) -> ResendEmailProvider:
    return ResendEmailProvider(
        "re_test_123456789", http_client=httpx.Client(), sleep=lambda s: None, **kw
    )


@respx.mock
def test_successful_send_returns_message_id_and_sends_expected_payload():
    route = respx.post(RESEND_API_URL).mock(
        return_value=httpx.Response(200, json={"id": "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"})
    )
    result = provider().send(MSG)
    assert result.message_id == "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
    assert result.provider == "resend"
    request = route.calls[0].request
    assert request.headers["Authorization"] == "Bearer re_test_123456789"
    assert request.headers["Idempotency-Key"] == "research-digest-abc-0"
    body = json.loads(request.content)
    assert body["from"] == MSG.sender and body["to"] == ["reader@example.com"]
    assert body["html"] == "<p>hi</p>" and body["text"] == "hi"
    assert {"name": "digest_date", "value": "2026-12-07"} in body["tags"]


@respx.mock
def test_validation_error_is_not_retried():
    route = respx.post(RESEND_API_URL).mock(
        return_value=httpx.Response(
            422, json={"name": "validation_error", "message": "Invalid `from` field."}
        )
    )
    with pytest.raises(EmailDeliveryError, match="422.*Invalid `from`") as exc:
        provider().send(MSG)
    assert exc.value.retryable is False
    assert route.call_count == 1


@respx.mock
def test_server_error_is_retried_then_succeeds():
    route = respx.post(RESEND_API_URL).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json={"id": "m1"})]
    )
    assert provider().send(MSG).message_id == "m1"
    assert route.call_count == 2
    # same idempotency key on both attempts -> provider dedups
    keys = {c.request.headers["Idempotency-Key"] for c in route.calls}
    assert keys == {"research-digest-abc-0"}


@respx.mock
def test_persistent_failure_raises_retryable_error():
    respx.post(RESEND_API_URL).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(EmailDeliveryError) as exc:
        provider(max_retries=2).send(MSG)
    assert exc.value.retryable is True


@respx.mock
def test_success_without_id_is_treated_as_failure():
    respx.post(RESEND_API_URL).mock(return_value=httpx.Response(200, json={}))
    with pytest.raises(EmailDeliveryError, match="no message id"):
        provider().send(MSG)


def test_missing_api_key_rejected():
    with pytest.raises(ValueError):
        ResendEmailProvider("")


def test_factory_validates_configuration(tmp_path):
    bad = Settings(_env_file=None, email_from="", email_to="", resend_api_key="")
    with pytest.raises(ConfigurationError) as exc:
        create_email_provider(bad)
    assert "RESEND_API_KEY" in str(exc.value) and "EMAIL_TO" in str(exc.value)
    good = Settings(
        _env_file=None,
        email_from="Digest <d@example.com>",
        email_to="r@example.com",
        resend_api_key="re_x_123456789",
    )
    assert create_email_provider(good).name == "resend"
