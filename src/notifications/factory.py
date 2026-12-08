"""Builds the configured EmailProvider."""

from __future__ import annotations

from src.core.config import Settings
from src.core.exceptions import ConfigurationError
from src.notifications.interfaces import EmailProvider
from src.notifications.resend_provider import ResendEmailProvider


def create_email_provider(settings: Settings) -> EmailProvider:
    settings.require_email()
    if settings.email_provider == "resend":
        return ResendEmailProvider(settings.resend_api_key.get_secret_value())
    raise ConfigurationError(f"unsupported EMAIL_PROVIDER: {settings.email_provider}")
