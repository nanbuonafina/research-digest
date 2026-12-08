"""Supabase client factory.

The service-role key is read from settings (environment) and never logged.
"""

from __future__ import annotations

from supabase import Client, create_client
from supabase.lib.client_options import SyncClientOptions

from src.core.config import Settings


def create_supabase_client(settings: Settings) -> Client:
    settings.require_supabase()
    options = SyncClientOptions(
        auto_refresh_token=False,
        persist_session=False,
        postgrest_client_timeout=60,
    )
    return create_client(
        settings.supabase_url,
        settings.supabase_service_role_key.get_secret_value(),
        options=options,
    )
