from datetime import datetime

from pbp_bot.reporting.history import History, RunRecord
from pbp_bot.reporting.status import health, render_status
from pbp_bot.scheduler.base import SchedState


def _rec(status, day="2026-11-10", target="2026-11-12"):
    return RunRecord(started=f"{day}T00:01:00-05:00", finished=f"{day}T00:02:00-05:00",
                     mode="BOOK", status=status, program="morning", target=target, detail="d")


def test_history_roundtrip_and_cap(tmp_path):
    h = History(tmp_path / "state" / "runs.json")
    assert h.load() == []
    for i in range(305):
        h.append(_rec("BOOKED" if i % 2 else "ERROR"))
    rows = h.load()
    assert len(rows) == 300 and rows[-1].status == "ERROR"


def test_render_status(cfg):
    cfg.password_source = "keychain"
    runs = [_rec("BOOKED"), _rec("ERROR", "2026-11-11", "2026-11-13"), _rec("DRY_RUN_OK", "2026-11-12")]
    sched = SchedState("linux-systemd-user", True, "timer active", "Sat 2026-11-14 00:01:00 EST")
    now = datetime(2026, 11, 12, 12, 0, tzinfo=cfg.tz)
    text = render_status(cfg, runs, sched, now)
    assert "status 🟢 OK" in text
    assert "Password: keychain (set)" in text
    assert "✅ installed" in text and "Sat 2026-11-16" not in text
    assert "Sat 2026-11-14 00:01 -> `morning` for Mon 2026-11-16" in text
    assert "Last booking: 2026-11-10 00:01" in text
    assert "**ERROR**" in text.split("Recent problems")[1]
    assert "player@example.com" in text


def test_health_flags_problems(cfg):
    state, reasons = health(cfg, [_rec("ERROR")], SchedState("x", False))
    assert state == "ATTENTION"
    joined = " ".join(reasons)
    assert "set-password" in joined and "schedule install" in joined and "ERROR" in joined


def test_status_never_shows_password(cfg):
    cfg.password, cfg.password_source = "Sup3r-Secret!", "env"
    text = render_status(cfg, [], None, datetime(2026, 11, 12, tzinfo=cfg.tz))
    assert "Sup3r-Secret!" not in text and "Password: env (set)" in text


def test_paid_warning_shown(cfg):
    from decimal import Decimal
    cfg.max_charge, cfg.allow_paid_bookings = Decimal("3.00"), True
    assert "PAID BOOKINGS ENABLED" in render_status(cfg, [], None, datetime(2026, 11, 12, tzinfo=cfg.tz))


def test_world_readable_env_is_flagged(cfg):
    cfg.env_file_private = False
    state, reasons = health(cfg, [], None)
    assert state == "ATTENTION" and any("chmod 600" in r for r in reasons)


def test_redaction_of_short_secrets(tmp_path):
    import logging
    from pbp_bot.reporting.logsetup import setup_logging
    log = setup_logging(tmp_path, ["ab"], console=False)
    log.info("value ab here")
    for h in log.handlers:
        h.flush()
    assert "ab" not in (tmp_path / "pbp-bot.log").read_text().replace("***", "")
    logging.getLogger("pbp").handlers.clear()
