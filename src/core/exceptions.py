"""Application exception hierarchy.

Each layer raises a specific subclass so that the workflow layer can decide
what to record (collection_runs / digest_history status) and how to exit.
"""


class ResearchDigestError(Exception):
    """Base class for all application errors."""


class ConfigurationError(ResearchDigestError):
    """Missing or invalid configuration."""


class CollectorError(ResearchDigestError):
    """The paper source (arXiv) could not be queried successfully."""


class ParseError(CollectorError):
    """The source returned a payload that could not be parsed."""


class RepositoryError(ResearchDigestError):
    """Persistence layer failure (Supabase / PostgreSQL)."""


class EmailDeliveryError(ResearchDigestError):
    """The e-mail provider rejected or failed to deliver a message."""

    def __init__(self, message: str, *, retryable: bool = False, status_code: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class FeedbackImportError(ResearchDigestError):
    """The feedback CSV is structurally invalid."""
