"""Supabase-backed repositories, bundled behind the ``Repositories`` port."""

from __future__ import annotations

from supabase import Client

from src.core.exceptions import RepositoryError
from src.database.repositories._base import run
from src.database.repositories.digests import SupabaseDigestRepository
from src.database.repositories.feedback import (
    SupabaseFeedbackRepository,
    SupabaseProfileRepository,
)
from src.database.repositories.papers import SupabasePaperRepository
from src.database.repositories.runs import SupabaseCollectionRunRepository

REQUIRED_MIGRATIONS = {"001", "002"}


class SupabaseRepositories:
    def __init__(self, client: Client):
        self._client = client
        self.papers = SupabasePaperRepository(client)
        self.runs = SupabaseCollectionRunRepository(client)
        self.digests = SupabaseDigestRepository(client)
        self.feedback = SupabaseFeedbackRepository(client)
        self.profiles = SupabaseProfileRepository(client)

    def ping(self) -> None:
        """Check connectivity, credentials and that migrations were applied."""
        try:
            response = run(
                "schema_migrations.check",
                lambda: self._client.table("schema_migrations").select("version").execute(),
            )
        except RepositoryError as exc:
            if "42501" in str(exc):
                raise RepositoryError(
                    f"{exc}. The backend key has no table privileges: apply "
                    "migrations/002_service_role_grants.sql in the Supabase SQL Editor."
                ) from exc
            raise
        applied = {r["version"] for r in response.data}
        missing = REQUIRED_MIGRATIONS - applied
        if missing:
            raise RepositoryError(f"database schema is missing migrations: {sorted(missing)}")


__all__ = ["SupabaseRepositories"]
