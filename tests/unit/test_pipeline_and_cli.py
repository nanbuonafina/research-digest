"""Daily pipeline end-to-end (mocks) and CLI wiring.

Covers the four acceptance scenarios: first run, second run on the same day,
connection failure, and scheduled execution (``--trigger scheduled``).
"""

from __future__ import annotations

import pytest

from src import main as cli
from src.core.exceptions import RepositoryError
from src.domain.models import DigestStatus, RunStatus
from src.workflows.daily_pipeline import run_daily
from tests.fakes import FakeEmailProvider, arxiv_unavailable


def steps(report):
    return {s.name: s.status for s in report.steps}


def test_scenario_1_first_run_end_to_end(ctx, repos, email):
    report = run_daily(ctx)
    assert report.ok, report.steps
    assert steps(report) == {
        "database": "ok",
        "profile": "ok",
        "collect": "ok",
        "generate_digest": "ok",
        "send_digest": "ok",
    }
    assert repos.papers.count() == 3
    assert len(email.sent) == 1
    (digest,) = repos.store.digests.values()
    assert digest.status is DigestStatus.SENT
    assert [r.status for r in repos.store.runs.values()] == [RunStatus.SUCCESS]
    assert len(repos.store.profiles) == 1


def test_scenario_2_second_run_same_day(ctx, repos, email, clock):
    run_daily(ctx)
    clock.advance(hours=2)
    report = run_daily(ctx)
    assert report.ok
    assert steps(report)["send_digest"] == "skipped"
    assert len(email.sent) == 1  # not resent
    assert repos.papers.count() == 3  # not duplicated
    assert len(repos.store.digests) == 1
    runs = sorted(repos.store.runs.values(), key=lambda r: r.started_at)
    assert len(runs) == 2 and runs[1].stats.papers_unchanged == 3  # second run recorded
    assert len(repos.store.profiles) == 1  # profile unchanged -> no new version


def test_scenario_3_arxiv_unavailable(ctx, repos, source, email, clock):
    source.error = arxiv_unavailable()
    report = run_daily(ctx)
    assert not report.ok
    assert steps(report)["collect"] == "failed"
    (run,) = repos.store.runs.values()
    assert run.status is RunStatus.FAILED and run.error_message
    # digest still produced from what is stored (nothing yet -> empty, not sent)
    assert steps(report)["generate_digest"] == "ok"
    assert email.sent == []
    # reprocessing after recovery works and covers the window again
    source.error = None
    clock.advance(hours=1)
    report2 = run_daily(ctx)
    assert steps(report2)["collect"] == "ok"
    assert repos.papers.count() == 3


def test_scenario_3_database_unavailable(ctx, repos, email):
    repos.ping_error = RepositoryError("schema_migrations.check failed: ConnectError")
    report = run_daily(ctx)
    assert not report.ok
    assert steps(report) == {"database": "failed"}
    assert email.sent == [] and repos.store.runs == {}


def test_email_failure_in_pipeline(ctx, repos):
    ctx.email_provider_factory = lambda: FakeEmailProvider(fail_times=10)
    report = run_daily(ctx)
    assert not report.ok and steps(report)["send_digest"] == "failed"
    (digest,) = repos.store.digests.values()
    assert digest.status is DigestStatus.FAILED
    # next run retries the unsent digest
    ctx.email_provider_factory = lambda: FakeEmailProvider()
    report = run_daily(ctx)
    assert report.ok and steps(report)["send_digest"] == "ok"


def test_digest_failure_stops_before_send(ctx, repos, email):
    repos.store.failures["digests.create"] = RepositoryError("digest_history.create failed")
    report = run_daily(ctx)
    assert steps(report)["generate_digest"] == "failed" and "send_digest" not in steps(report)
    assert email.sent == []


def test_missing_profile_is_warning_only(ctx, tmp_path):
    ctx.settings.profile_file.unlink()
    report = run_daily(ctx)
    assert steps(report)["profile"] == "warning" and report.ok


# -- CLI -------------------------------------------------------------------------------


@pytest.fixture
def wired(monkeypatch, ctx, settings):
    """Make the CLI use the in-memory context and test settings."""
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    built = {}

    def fake_build(s, trigger="manual"):
        ctx.trigger = trigger
        built["trigger"] = trigger
        return ctx

    monkeypatch.setattr("src.workflows.context.build_context", fake_build)
    return built


def test_cli_daily_scheduled_trigger(wired, repos, capsys):
    code = cli.main(["--trigger", "scheduled", "daily"])
    out = capsys.readouterr().out
    assert code == 0 and "Daily pipeline OK" in out
    assert wired["trigger"] == "scheduled"
    assert all(r.trigger == "scheduled" for r in repos.store.runs.values())


def test_cli_individual_steps(wired, capsys):
    assert cli.main(["collect"]) == 0
    assert cli.main(["generate-digest"]) == 0
    assert cli.main(["send-digest"]) == 0
    assert cli.main(["send-digest"]) == 0  # already sent: success, no resend
    out = capsys.readouterr().out
    assert "Collection success: found=3 inserted=3" in out
    assert "status=generated, selected=3/3" in out
    assert "sent (provider message id: msg-1)" in out
    assert "already sent" in out


def test_cli_status(wired, capsys):
    cli.main(["daily"])
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "papers stored     : 3" in out and "sent" in out
    assert "test-service-role" not in out and "re_test_key" not in out


def test_cli_failure_exit_code(wired, source):
    source.error = arxiv_unavailable()
    assert cli.main(["collect"]) == 1


def test_cli_configuration_error_exit_code(monkeypatch):
    from src.core.exceptions import ConfigurationError

    def boom():
        raise ConfigurationError("Invalid configuration: SUPABASE_URL")

    monkeypatch.setattr(cli, "get_settings", boom)
    assert cli.main(["status"]) == 2


def test_cli_send_requires_email_config(monkeypatch, wired, tmp_path):
    from tests.conftest import make_settings

    monkeypatch.setattr(cli, "get_settings", lambda: make_settings(tmp_path, resend_api_key=""))
    assert cli.main(["send-digest"]) == 2


def test_cli_feedback_import(wired, tmp_path, capsys):
    cli.main(["collect"])
    csv = tmp_path / "labels.csv"
    csv.write_text("arxiv_id,is_relevant,reason\n2612.00001,true,great\n", encoding="utf-8")
    assert cli.main(["feedback-import", "--file", str(csv)]) == 0
    assert "Imported:                  1" in capsys.readouterr().out


def test_cli_feedback_template(wired, tmp_path, capsys):
    cli.main(["daily"])
    out = tmp_path / "t.csv"
    assert cli.main(["feedback-template", "--output", str(out)]) == 0
    assert out.read_text(encoding="utf-8").splitlines()[1].startswith("2612.")


def test_cli_rejects_bad_date():
    with pytest.raises(SystemExit):
        cli.main(["generate-digest", "--date", "07/12/2026"])
