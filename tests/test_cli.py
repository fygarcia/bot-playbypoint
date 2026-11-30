"""End-to-end CLI behaviour with the browser flow mocked out (no network)."""
import re
import tomllib

import pytest

from pbp_bot import flow
from pbp_bot.cli import main
from pbp_bot.config import load_config
from pbp_bot.reporting.history import History


@pytest.fixture
def ready(monkeypatch, config_file):
    monkeypatch.setenv("PBP_PASSWORD", "pw-not-logged-123")
    monkeypatch.setattr("pbp_bot.commands.status_cmd.backend",
                        lambda: type("B", (), {"query": staticmethod(lambda s: None)}))
    return config_file


def _fake_attempt(status, total="$ 0.00", calls=None):
    def attempt(cfg, program, target, *, dry_run, capture, tag):
        if calls is not None:
            calls.append((program.key, target.isoformat(), dry_run))
        return flow.Result(status, f"fake {status} pw-not-logged-123", total, None)
    return attempt


def test_bare_flags_mean_run_and_result_line(monkeypatch, ready, tmp_path):
    calls = []
    monkeypatch.setattr(flow, "attempt", _fake_attempt("DRY_RUN_OK", calls=calls))
    rc = main(["--dry-run", "--date", "2026-11-16", "--config", str(ready)])
    assert rc == 0 and calls == [("morning", "2026-11-16", True)]
    log = (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8")
    assert re.search(r"RESULT DRY_RUN_OK mode=DRY-RUN program=morning target=2026-11-16 total=\$ 0.00 attempts=1", log)
    assert "pw-not-logged-123" not in log  # redacted everywhere
    assert "***" in log
    cfg = load_config(config_file=str(ready))
    assert History(cfg.history_file).load()[-1].status == "DRY_RUN_OK"
    assert "DRY_RUN_OK" in cfg.status_file.read_text(encoding="utf-8")


def test_booked_marks_state_and_skips_next_time(monkeypatch, ready):
    calls = []
    monkeypatch.setattr(flow, "attempt", _fake_attempt("BOOKED", calls=calls))
    assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 0
    assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 0
    assert len(calls) == 1  # second run stopped at the local state check


def test_unsafe_exit_code(monkeypatch, ready):
    monkeypatch.setattr(flow, "attempt", _fake_attempt("ABORT_UNSAFE", "$ 10.00"))
    assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 1


def test_missing_player_name_is_an_error(monkeypatch, ready):
    monkeypatch.setenv("PBP_PLAYER_NAME", "")
    text = ready.read_text().replace('player_name = "Jane Example"', 'player_name = ""')
    ready.write_text(text)
    monkeypatch.setattr(flow, "attempt", _fake_attempt("BOOKED"))
    assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 1


def test_init_non_interactive(tmp_path):
    out = tmp_path / "new.toml"
    rc = main(["init", "--non-interactive", "--output", str(out), "--email", "me@example.com",
               "--player", "Me Example", "--timezone", "America/Chicago",
               "--program", "evening=https://app.playbypoint.com/programs/evening-play@Tue,Thu"])
    assert rc == 0
    doc = tomllib.loads(out.read_text(encoding="utf-8"))
    assert doc["account"]["email"] == "me@example.com"
    assert doc["programs"][0]["target_weekdays"] == ["Tue", "Thu"]
    assert doc["safety"] == {"max_charge": "0.00", "allow_paid_bookings": False}
    cfg = load_config(config_file=str(out), need_secrets=False)
    assert cfg.timezone == "America/Chicago"
    with pytest.raises(SystemExit, match="already exists"):
        main(["init", "--non-interactive", "--output", str(out), "--email", "x@y.z", "--player", "X"])


def test_init_from_example(tmp_path):
    out = tmp_path / "c.toml"
    assert main(["init", "--non-interactive", "--output", str(out), "--email", "me@example.com",
                 "--player", "Me", "--from-example", "patch-reef-open-play"]) == 0
    cfg = load_config(config_file=str(out), need_secrets=False)
    assert [p.key for p in cfg.programs] == ["morning", "weekend"]


def test_status_command_runs_without_password(ready, monkeypatch, capsys):
    monkeypatch.delenv("PBP_PASSWORD")
    assert main(["status", "--config", str(ready), "--no-scheduler-check"]) == 0
    assert "Password: missing" in capsys.readouterr().out


# External monitors (e.g. a monitoring wrapper/digest) parse this exact prefix. Do not change it.
RESULT_RE = re.compile(r"RESULT (?P<status>[A-Z_]+) mode=(?P<mode>BOOK|DRY-RUN) program=(?P<program>\S+) "
                       r"target=(?P<target>\d{4}-\d{2}-\d{2}) total=(?P<total>.+?) attempts=(?P<attempts>\d+)")


@pytest.mark.parametrize("status,args", [
    ("BOOKED", []), ("DRY_RUN_OK", ["--dry-run"]), ("ABORT_UNSAFE", []), ("FULL", []),
    ("CONFIRM_CLICKED_UNVERIFIED", []),
])
def test_result_line_format_is_locked(monkeypatch, ready, tmp_path, status, args):
    monkeypatch.setattr(flow, "attempt", _fake_attempt(status))
    main(["run", "--date", "2026-11-16", "--config", str(ready), *args])
    lines = [ln for ln in (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8").splitlines()
             if " RESULT " in ln]
    m = RESULT_RE.search(lines[-1])
    assert m, lines[-1]
    assert m["status"] == status and m["program"] == "morning" and m["target"] == "2026-11-16"
    assert m["mode"] == ("DRY-RUN" if args else "BOOK") and m["attempts"] == "1"
    assert " detail=" in lines[-1] and " screenshot=" in lines[-1]


def test_player_name_error_line_keeps_format(monkeypatch, ready, tmp_path):
    ready.write_text(ready.read_text().replace('player_name = "Jane Example"', 'player_name = ""'))
    main(["run", "--date", "2026-11-16", "--config", str(ready)])
    log = (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8")
    assert RESULT_RE.search(log)["status"] == "ERROR"


def test_second_overlapping_run_is_locked_out(monkeypatch, ready, tmp_path):
    from pbp_bot.runlock import RunLock
    calls = []
    monkeypatch.setattr(flow, "attempt", _fake_attempt("BOOKED", calls=calls))
    held = RunLock(tmp_path / "state" / "run.lock")
    assert held.acquire()
    try:
        assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 1
    finally:
        held.release()
    assert calls == []  # never reached the browser
    log = (tmp_path / "logs" / "pbp-bot.log").read_text(encoding="utf-8")
    assert RESULT_RE.search(log)["status"] == "LOCKED"
    assert main(["run", "--date", "2026-11-16", "--config", str(ready)]) == 0 and len(calls) == 1


def test_stale_lock_is_taken_over(tmp_path):
    import os
    import time
    from pbp_bot.runlock import STALE_AFTER, RunLock
    p = tmp_path / "run.lock"
    p.write_text("pid=1")
    old = time.time() - STALE_AFTER - 10
    os.utime(p, (old, old))
    with RunLock(p) as lk:
        assert lk.acquire()
    assert not p.exists()
