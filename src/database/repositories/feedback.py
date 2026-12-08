"""Supabase implementations of FeedbackRepository and ProfileRepository."""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from supabase import Client

from src.database.repositories._base import ID_CHUNK, WRITE_CHUNK, chunks, parse_ts, run
from src.domain.models import Feedback, InterestProfile


class SupabaseFeedbackRepository:
    table = "paper_feedback"

    def __init__(self, client: Client):
        self._client = client

    def existing_hashes(self, hashes: Sequence[str]) -> set[str]:
        found: set[str] = set()
        for chunk in chunks(sorted(set(hashes)), ID_CHUNK):
            response = run(
                "paper_feedback.existing_hashes",
                lambda c=chunk: (
                    self._client.table(self.table)
                    .select("import_hash")
                    .in_("import_hash", list(c))
                    .execute()
                ),
            )
            found.update(r["import_hash"] for r in response.data)
        return found

    def insert_many(self, items: Sequence[Feedback]) -> int:
        rows = [
            {
                "paper_id": str(f.paper_id),
                "is_relevant": f.is_relevant,
                "reason": f.reason,
                "source": f.source.value,
                "import_hash": f.import_hash,
            }
            for f in items
        ]
        for chunk in chunks(rows, WRITE_CHUNK):
            run(
                "paper_feedback.insert",
                lambda c=chunk: (
                    self._client.table(self.table).insert(list(c), returning="minimal").execute()
                ),
            )
        return len(rows)

    def count(self) -> int:
        response = run(
            "paper_feedback.count",
            lambda: self._client.table(self.table).select("id", count="exact", head=True).execute(),
        )
        return response.count or 0


class SupabaseProfileRepository:
    table = "interest_profiles"

    def __init__(self, client: Client):
        self._client = client

    def get_active(self, name: str) -> InterestProfile | None:
        response = run(
            "interest_profiles.get_active",
            lambda: (
                self._client.table(self.table)
                .select("*")
                .eq("name", name)
                .eq("is_active", True)
                .limit(1)
                .execute()
            ),
        )
        if not response.data:
            return None
        row = response.data[0]
        return InterestProfile(
            id=UUID(row["id"]),
            name=row["name"],
            content=row["content"],
            content_hash=row["content_hash"],
            version=row["version"],
            is_active=row["is_active"],
            created_at=parse_ts(row.get("created_at")),
        )

    def latest_version(self, name: str) -> int:
        response = run(
            "interest_profiles.latest_version",
            lambda: (
                self._client.table(self.table)
                .select("version")
                .eq("name", name)
                .order("version", desc=True)
                .limit(1)
                .execute()
            ),
        )
        return response.data[0]["version"] if response.data else 0

    def activate_new_version(self, profile: InterestProfile) -> InterestProfile:
        # 1) insert inactive, 2) deactivate current, 3) activate new.
        # The partial unique index guarantees at most one active row per name.
        response = run(
            "interest_profiles.insert",
            lambda: (
                self._client.table(self.table)
                .insert(
                    {
                        "name": profile.name,
                        "content": profile.content,
                        "content_hash": profile.content_hash,
                        "version": profile.version,
                        "is_active": False,
                    }
                )
                .execute()
            ),
        )
        new_id = response.data[0]["id"]
        run(
            "interest_profiles.deactivate",
            lambda: (
                self._client.table(self.table)
                .update({"is_active": False}, returning="minimal")
                .eq("name", profile.name)
                .eq("is_active", True)
                .execute()
            ),
        )
        run(
            "interest_profiles.activate",
            lambda: (
                self._client.table(self.table)
                .update({"is_active": True}, returning="minimal")
                .eq("id", new_id)
                .execute()
            ),
        )
        return profile.model_copy(update={"id": UUID(new_id), "is_active": True})
