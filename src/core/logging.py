"""Structured logging.

* Console: concise human-readable lines.
* File: one JSON object per line in ``logs/research_digest.log``, rotated daily
  (30 days kept).
* Every record carries the current ``run_id`` (a contextvar set by the CLI), so
  all lines produced by one execution can be correlated.
* A redaction filter masks anything that looks like a credential.

Usage::

    log = get_logger(__name__)
    log.info("collection finished", extra={"papers_inserted": 12})
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import uuid
from datetime import UTC, datetime
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path

_run_id: contextvars.ContextVar[str] = contextvars.ContextVar("run_id", default="-")

LOG_FILE_NAME = "research_digest.log"

# Attributes present on every LogRecord; anything else came from ``extra=``.
_STANDARD_ATTRS = set(
    logging.LogRecord("x", logging.INFO, "x", 0, "x", None, None).__dict__.keys()
) | {"message", "asctime", "run_id"}

_SECRET_PATTERNS = [
    re.compile(r"(re_[A-Za-z0-9_]{8,})"),  # Resend keys
    re.compile(r"(eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})"),  # JWTs
    re.compile(r"(sb_secret_[A-Za-z0-9_\-]{8,})"),  # Supabase secret keys
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]+"),
]
_SENSITIVE_KEYS = {"api_key", "apikey", "password", "token", "secret", "authorization", "key"}


def new_run_id() -> str:
    return uuid.uuid4().hex[:12]


def set_run_id(run_id: str) -> contextvars.Token[str]:
    return _run_id.set(run_id)


def get_run_id() -> str:
    return _run_id.get()


def redact(text: str) -> str:
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub(
            lambda m: (m.group(1) if m.group(0).lower().startswith("bearer") else "") + "***",
            text,
        )
    return text


class _RunIdFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.run_id = _run_id.get()
        return True


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if record.args:
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        for key in list(record.__dict__):
            if key in _STANDARD_ATTRS:
                continue
            if key.lower() in _SENSITIVE_KEYS:
                record.__dict__[key] = "***"
            elif isinstance(record.__dict__[key], str):
                record.__dict__[key] = redact(record.__dict__[key])
        return True


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "run_id": getattr(record, "run_id", "-"),
            "msg": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc"] = redact(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


class ConsoleFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        extras = {
            k: v
            for k, v in record.__dict__.items()
            if k not in _STANDARD_ATTRS and not k.startswith("_")
        }
        line = (
            f"{ts} {record.levelname:<7} [{getattr(record, 'run_id', '-')}] {record.getMessage()}"
        )
        if extras:
            line += " " + " ".join(f"{k}={v}" for k, v in extras.items())
        if record.exc_info and record.levelno >= logging.ERROR:
            line += "\n" + redact(self.formatException(record.exc_info))
        return line


_configured = False


def configure_logging(level: str = "INFO", log_dir: Path | None = None) -> None:
    """Configure root logging once. Safe to call multiple times."""
    global _configured
    root = logging.getLogger()
    if _configured:
        root.setLevel(level)
        return

    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)

    console = logging.StreamHandler()
    console.setFormatter(ConsoleFormatter())
    console.addFilter(_RunIdFilter())
    console.addFilter(_RedactFilter())
    root.addHandler(console)

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            log_dir / LOG_FILE_NAME, when="midnight", backupCount=30, encoding="utf-8", utc=False
        )
        file_handler.setFormatter(JsonFormatter())
        file_handler.addFilter(_RunIdFilter())
        file_handler.addFilter(_RedactFilter())
        root.addHandler(file_handler)

    # Third-party libraries are chatty at INFO (and httpx logs full URLs).
    for noisy in ("httpx", "httpcore", "hpack", "postgrest", "supabase", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
