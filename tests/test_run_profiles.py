"""`pbp-bot run` with several profiles (browser flows mocked; no network)."""
import re

import pytest

from pbp_bot import flow
from pbp_bot.cli import main
from pbp_bot.config import load_config
from pbp_bot.court import flow as court_flow
from pbp_bot.reporting.history import History
from test_cli import RESULT_RE
from test_profiles import COURT


@pytest.fixture
def multi(monkeypatch, config_file):
    config_file.write_text(config_file.read_text() + COURT)
    monkeypatch.setenv("PBP_PASSWORD", "fake-pw-x")
    monkeypatch.setenv("PBP_PARTNER_EMAIL", "partner@example.com")
    monkeypatch.setenv("PBP_PARTNER_PASSWORD", "pw-partner-456")
    monkeypatch.setattr("pbp_bot.commands.status_cmd.backend",
                        lambda: type("B", (), {"query": staticmethod(lambda s: None)}))
    return config_file


def _fakes(monkeypatch, calls, open_status="DRY_RUN_OK", court_statuses=("DRY_RUN_OK",)):
    seq = list(court_statuses)

    def open_play(cfg, program, target, *, dry_run, capture, tag):
        calls.append(("open", program.key, target.isoformat(), dry_run))
        return flow.Result(open_status, "fake open", "$ 0.00")

    def court(prof, target, *, dry_run, capture, tag):
        calls.append(("court", prof.name, target.isoformat(), dry_run))
        st = seq.pop(0) if len(seq) > 1 else seq[0]
        return flow.Result(st, "fake court pw-partner-456", "$ 0.00")

    monkeypatch.setattr(flow, "attempt", open_play)
    monkeypatch.setattr(court_flow, "attempt", court)


def _results(tmp_path):
    return [ln for ln in (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8").splitlines()
            if " RESULT " in ln]


def test_court_dry_run_for_a_date_and_profile_field_last(monkeypatch, multi, tmp_path):
    calls = []
    _fakes(monkeypatch, calls)
    rc = main(["run", "--dry-run", "--profile", "partner", "--date", "2026-12-03", "--config", str(multi)])
    assert rc == 0 and calls == [("court", "partner", "2026-12-03", True)]
    line = _results(tmp_path)[-1]
    m = RESULT_RE.search(line)
    assert m and (m["status"], m["program"], m["target"], m["mode"]) == ("DRY_RUN_OK", "partner", "2026-12-03", "DRY-RUN")
    assert line.endswith(" profile=partner")
    assert "pw-partner-456" not in (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8")
    cfg = load_config(config_file=str(multi))
    rec = History(cfg.history_file).load()[-1]
    assert (rec.profile, rec.program, rec.status) == ("partner", "partner", "DRY_RUN_OK")


def test_saturday_run_books_both_profiles(monkeypatch, multi, tmp_path):
    from datetime import datetime
    calls = []
    _fakes(monkeypatch, calls, "BOOKED", ("BOOKED",))
    cfg = load_config(config_file=str(multi))
    monkeypatch.setattr("pbp_bot.commands.run.now_in", lambda c: datetime(2026, 11, 28, 0, 1, tzinfo=cfg.tz))
    assert main(["run", "--config", str(multi)]) == 0
    assert calls == [("open", "morning", "2026-11-30", False), ("court", "partner", "2026-12-02", False)]
    profiles = [ln.rsplit("profile=", 1)[1] for ln in _results(tmp_path)]
    assert profiles == ["default", "partner"]
    # local state is per profile: a second run books nothing
    calls.clear()
    assert main(["run", "--config", str(multi)]) == 0 and calls == []
    state = (tmp_path / "state" / "booked.json").read_text()
    assert '"morning:2026-11-30"' in state and '"partner/partner:2026-12-02"' in state


def test_round_robin_retry_does_not_delay_other_profile(monkeypatch, multi, tmp_path):
    """Court date not open on the first pass: open play still finishes on the first round."""
    from datetime import datetime, timedelta
    calls = []
    _fakes(monkeypatch, calls, "BOOKED", ("NOT_OPEN_YET", "DRY_RUN_OK"))
    cfg = load_config(config_file=str(multi))
    clock = [datetime(2026, 11, 28, 0, 1, tzinfo=cfg.tz)]

    def fake_now(c):
        return clock[0]

    def fake_sleep(s):
        clock[0] += timedelta(seconds=s)
    monkeypatch.setattr("pbp_bot.commands.run.now_in", fake_now)
    monkeypatch.setattr("pbp_bot.commands.run.time.sleep", fake_sleep)
    assert main(["run", "--dry-run", "--config", str(multi)]) == 0
    assert [c[:2] for c in calls] == [("open", "morning"), ("court", "partner"), ("court", "partner")]
    court_line = [ln for ln in _results(tmp_path) if ln.endswith("profile=partner")][-1]
    assert RESULT_RE.search(court_line)["attempts"] == "2"


def test_missing_login_for_one_profile_does_not_block_the_other(monkeypatch, multi, tmp_path):
    monkeypatch.delenv("PBP_PARTNER_EMAIL")
    from datetime import datetime
    calls = []
    _fakes(monkeypatch, calls, "BOOKED")
    cfg = load_config(config_file=str(multi))
    monkeypatch.setattr("pbp_bot.commands.run.now_in", lambda c: datetime(2026, 11, 28, 0, 1, tzinfo=cfg.tz))
    assert main(["run", "--config", str(multi)]) == 1  # the partner profile could not run
    assert calls == [("open", "morning", "2026-11-30", False)]
    err = [ln for ln in _results(tmp_path) if "RESULT ERROR" in ln][0]
    assert "PBP_PARTNER_EMAIL" in err and err.endswith("profile=partner") and RESULT_RE.search(err)


def test_per_profile_lock(monkeypatch, multi, tmp_path):
    from pbp_bot.runlock import RunLock
    calls = []
    _fakes(monkeypatch, calls)
    held = RunLock(tmp_path / "state" / "run-partner.lock")
    assert held.acquire()
    try:
        assert main(["run", "--dry-run", "--profile", "partner", "--date", "2026-12-02",
                     "--config", str(multi)]) == 1
        # the default profile has its own lock and still runs
        assert main(["run", "--dry-run", "--date", "2026-11-16", "--config", str(multi)]) == 0
    finally:
        held.release()
    assert calls == [("open", "morning", "2026-11-16", True)]
    assert any(re.search(r"RESULT LOCKED .*profile=partner$", ln) for ln in _results(tmp_path))


def test_status_lists_profiles(monkeypatch, multi):
    from datetime import datetime
    from pbp_bot.reporting.status import render_status
    cfg = load_config(config_file=str(multi))
    text = render_status(cfg, [], None, datetime(2026, 11, 27, 12, 0, tzinfo=cfg.tz))
    assert "## Profiles" in text and "`partner` court" in text
    assert "Pickleball 1 > Pickleball 3" in text and "Wed 17:00-18:00" in text
    assert "-> `partner/partner` for Wed 2026-12-02" in text
    assert "pw-partner-456" not in text and "Guest Name" not in text  # guest names stay out of reports


def test_disabled_profile_dry_run_only(monkeypatch, multi, tmp_path):
    multi.write_text(multi.read_text() + "enabled = false\n")
    calls = []
    _fakes(monkeypatch, calls, court_statuses=("BOOKED",))
    args = ["run", "--profile", "partner", "--date", "2026-12-02", "--config", str(multi)]
    assert main(args) == 1 and calls == []
    assert "is disabled" in _results(tmp_path)[-1]
    assert main(args[:1] + ["--dry-run"] + args[1:]) == 0 and len(calls) == 1


def test_scheduler_time_of_court_only_config(tmp_path):
    from pbp_bot.scheduler.base import build_spec
    p = tmp_path / "config.toml"
    p.write_text(COURT + 'booking_time = "00:03"\nretry_until = "00:12"\n')
    spec = build_spec(load_config(config_file=str(p), need_secrets=False), "uv")
    assert (spec.hour, spec.minute, spec.club_weekdays) == (0, 3, [5])


# ---- booking-window gating: one timer fires at 00:01 (open play) and 07:00 (court) ----
def _at(monkeypatch, multi, hh, mm, day=28):
    from datetime import datetime
    cfg = load_config(config_file=str(multi))
    monkeypatch.setattr("pbp_bot.commands.run.now_in",
                        lambda c: datetime(2026, 11, day, hh, mm, tzinfo=cfg.tz))


@pytest.fixture
def court_at_7(multi):
    multi.write_text(multi.read_text() + 'booking_time = "07:00"\nretry_until = "07:10"\n')
    return multi


def test_midnight_run_skips_court_profile_until_7(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls, "BOOKED", ("BOOKED",))
    _at(monkeypatch, court_at_7, 0, 1)
    assert main(["run", "--config", str(court_at_7)]) == 0
    assert calls == [("open", "morning", "2026-11-30", False)]  # no court attempt, no long wait
    log = (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8")
    assert "skip partner" in log and "booking opens at 07:00" in log
    assert not (tmp_path / "state" / "run-partner.lock").exists()


def test_7am_run_books_court_and_skips_closed_open_play(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls, "BOOKED", ("BOOKED",))
    _at(monkeypatch, court_at_7, 7, 0)
    assert main(["run", "--config", str(court_at_7)]) == 0
    assert calls == [("court", "partner", "2026-12-02", False)]


def test_timer_slightly_early_still_counts(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls, "BOOKED", ("BOOKED",))
    _at(monkeypatch, court_at_7, 6, 59)
    assert main(["run", "--config", str(court_at_7)]) == 0
    assert calls == [("court", "partner", "2026-12-02", False)]


def test_only_skipped_profiles_is_nothing_to_do(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls)
    _at(monkeypatch, court_at_7, 0, 1)
    assert main(["run", "--profile", "partner", "--config", str(court_at_7)]) == 0 and calls == []
    assert "RESULT NOTHING_TO_DO run_day=Sat 2026-11-28" in _results(tmp_path)[-1]
    rec = History(load_config(config_file=str(court_at_7)).history_file).load()[-1]
    assert rec.status == "NOTHING_TO_DO" and "booking opens at 07:00" in rec.detail


def test_date_or_until_overrides_the_window(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls)
    _at(monkeypatch, court_at_7, 0, 1)
    assert main(["run", "--dry-run", "--profile", "partner", "--date", "2026-12-02",
                 "--config", str(court_at_7)]) == 0
    assert main(["run", "--dry-run", "--until", "00:02", "--config", str(court_at_7)]) == 0
    assert [c[:2] for c in calls] == [("court", "partner"), ("open", "morning"), ("court", "partner")]


def test_daytime_manual_run_still_tries_once(monkeypatch, court_at_7, tmp_path):
    calls = []
    _fakes(monkeypatch, calls)
    _at(monkeypatch, court_at_7, 14, 0)
    assert main(["run", "--dry-run", "--config", str(court_at_7)]) == 0
    assert calls == [("open", "morning", "2026-11-30", True), ("court", "partner", "2026-12-02", True)]
