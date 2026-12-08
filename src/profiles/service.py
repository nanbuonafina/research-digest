"""Interest-profile versioning.

``profiles/interest_profile.md`` is the human-editable source of truth. Every
time its content changes, ``sync_profile`` stores a new version in
``interest_profiles`` and makes it the active one, so the evolution of the
user's interests is preserved for future recommendation/evaluation work.

In V1 the profile is *not* used as a hard filter (selection uses configured
categories/keywords); it is passed along as context to the ranker so future
implementations (TF-IDF, embeddings) can use it without pipeline changes.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from src.core.exceptions import ConfigurationError
from src.core.logging import get_logger
from src.domain.models import InterestProfile
from src.domain.ports import ProfileRepository

log = get_logger(__name__)

DEFAULT_PROFILE_NAME = "default"


def read_profile(path: Path) -> str:
    if not path.is_file():
        raise ConfigurationError(f"interest profile not found: {path}")
    content = path.read_text(encoding="utf-8").replace("\r\n", "\n").strip() + "\n"
    if not content.strip():
        raise ConfigurationError(f"interest profile is empty: {path}")
    return content


def content_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ProfileSyncResult:
    profile: InterestProfile
    created: bool


def sync_profile(
    repo: ProfileRepository, path: Path, name: str = DEFAULT_PROFILE_NAME
) -> ProfileSyncResult:
    content = read_profile(path)
    digest = content_hash(content)
    active = repo.get_active(name)
    if active is not None and active.content_hash == digest:
        return ProfileSyncResult(profile=active, created=False)

    version = repo.latest_version(name) + 1
    profile = repo.activate_new_version(
        InterestProfile(name=name, content=content, content_hash=digest, version=version)
    )
    log.info("interest profile version stored", extra={"profile": name, "version": version})
    return ProfileSyncResult(profile=profile, created=True)
