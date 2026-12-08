"""Settings validation and structured logging."""

from __future__ import annotations

import json
import logging

import pytest
from pydantic import ValidationError

from src.core.config import Settings
from src.core.logging import ConsoleFormatter, JsonFormatter, _RedactFilter, redact, set_run_id


def test_defaults_match_specification():
    s = Settings(_env_file=None)
    assert s.app_timezone == "America/Recife"
    assert s.arxiv_categories == [
        "cs.AI",
        "cs.LG",
        "cs.CL",
        "cs.CV",
        "cs.SE",
        "cs.IR",
        "cs.CR",
        "cs.RO",
    ]
    assert s.digest_max_papers == 10 and s.digest_send_empty is False
    assert s.email_provider == "resend"


def test_csv_lists_are_parsed_from_env(monkeypatch):
    monkeypatch.setenv("ARXIV_CATEGORIES", " cs.AI , cs.CL ,")
    monkeypatch.setenv("SELECTION_KEYWORDS", "large language model, RAG")
    monkeypatch.setenv("EMAIL_TO", "a@example.com,b@example.com")
    s = Settings(_env_file=None)
    assert s.arxiv_categories == ["cs.AI", "cs.CL"]
    assert s.selection_keywords == ["large language model", "RAG"]
    assert s.email_to == ["a@example.com", "b@example.com"]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("arxiv_categories", "not a category!"),
        ("app_timezone", "Mars/Olympus"),
        ("scheduler_time", "25:00"),
        ("arxiv_max_results", 0),
        ("digest_max_papers", 0),
        ("supabase_url", "http://insecure.example.com"),
        ("selection_keyword_mode", "sometimes"),
    ],
)
def test_invalid_values_rejected(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_empty_categories_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, arxiv_categories="")


def test_secret_values_are_not_exposed_in_repr():
    s = Settings(
        _env_file=None, supabase_service_role_key="super-secret", resend_api_key="re_supersecret123"
    )
    assert "super-secret" not in repr(s) and "re_supersecret123" not in repr(s)


def test_supabase_and_email_problems():
    s = Settings(_env_file=None, email_to="not-an-email", email_from="x@y.com")
    assert "SUPABASE_URL is not set" in s.supabase_problems()
    assert any("EMAIL_TO" in p for p in s.email_problems())
    ok = Settings(
        _env_file=None,
        email_to="a@b.com",
        email_from="Name <x@y.com>",
        resend_api_key="re_abcdefghi",
    )
    assert ok.email_problems() == []


def test_selection_categories_default_to_collection_categories():
    s = Settings(_env_file=None, arxiv_categories="cs.AI,cs.CL")
    assert s.effective_selection_categories == ["cs.AI", "cs.CL"]
    s2 = Settings(_env_file=None, arxiv_categories="cs.AI,cs.CL", selection_categories="cs.CL")
    assert s2.effective_selection_categories == ["cs.CL"]


# -- logging -------------------------------------------------------------------


def _record(msg: str, **extra) -> logging.LogRecord:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, msg, None, None)
    for k, v in extra.items():
        setattr(record, k, v)
    record.run_id = "abc123"
    return record


def test_redact_known_secret_shapes():
    text = (
        "key re_AbCdEf123456789 jwt eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZSJ9.abcdefghijklmn "
        "Bearer sk-live-123 sb_secret_abcdefghijkl"
    )
    out = redact(text)
    assert "re_AbCdEf123456789" not in out
    assert "eyJhbGci" not in out
    assert "sk-live-123" not in out
    assert "sb_secret_abcdefghijkl" not in out


def test_redact_filter_masks_sensitive_extra_keys():
    record = _record("sending with re_abcdefghijkl", api_key="re_secretvalue1", count=3)
    _RedactFilter().filter(record)
    assert "re_abcdefghijkl" not in record.getMessage()
    assert record.api_key == "***" and record.count == 3


def test_json_formatter_emits_structured_line():
    set_run_id("abc123")
    line = JsonFormatter().format(_record("collection finished", papers_inserted=12))
    data = json.loads(line)
    assert data["msg"] == "collection finished"
    assert data["run_id"] == "abc123"
    assert data["papers_inserted"] == 12
    assert data["level"] == "INFO" and "ts" in data


def test_console_formatter_includes_run_id_and_extras():
    line = ConsoleFormatter().format(_record("hello", n=1))
    assert "[abc123] hello n=1" in line


def test_new_supabase_secret_key_name_is_accepted(monkeypatch):
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_secret_abc123")
    s = Settings(_env_file=None, supabase_url="https://x.supabase.co")
    assert s.supabase_service_role_key.get_secret_value() == "sb_secret_abc123"
    assert s.supabase_problems() == []


def test_legacy_service_role_key_name_still_works(monkeypatch):
    monkeypatch.delenv("SUPABASE_SECRET_KEY", raising=False)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "eyJlegacy")
    assert Settings(_env_file=None).supabase_service_role_key.get_secret_value() == "eyJlegacy"
