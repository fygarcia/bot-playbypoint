import plistlib
import xml.dom.minidom
from datetime import date

import pytest

from pbp_bot.scheduler import base, linux, macos, windows
from pbp_bot.scheduler.base import ScheduleSpec, build_spec


@pytest.fixture
def spec(cfg):
    return build_spec(cfg, uv_path="/usr/bin/uv")


@pytest.fixture
def same_tz(spec):
    """Pretend this computer is in the club's zone (New York). Works on every OS."""
    spec.local_tz = "America/New_York"


def test_spec_from_config(spec, cfg):
    assert spec.club_weekdays == [0, 1, 2, 3, 5, 6] and (spec.hour, spec.minute) == (0, 1)
    assert spec.command[:5] == ["/usr/bin/uv", "run", "--project", str(base.PROJECT_DIR), "pbp-bot"]
    assert spec.command[-2:] == ["--config", str(cfg.config_path)]


def test_local_triggers_same_zone(spec, same_tz):
    assert base.local_triggers(spec, date(2026, 11, 29)) == {(0, 1): {0, 1, 2, 3, 5, 6}}
    assert base.tz_drift_warning(spec, 2026) is None


def test_local_triggers_other_zone_shifts_day(spec):
    # 00:01 New York = 21:01 the previous evening in Los Angeles (same DST rules: no warning)
    spec.local_tz = "America/Los_Angeles"
    assert base.local_triggers(spec, date(2026, 11, 29)) == {(21, 1): {6, 0, 1, 2, 4, 5}}
    assert base.tz_drift_warning(spec, 2026) is None
    spec.local_tz = "Europe/Lisbon"  # 05:01 next morning in winter; DST switches on other dates
    assert base.local_triggers(spec, date(2026, 11, 29)) == {(5, 1): {0, 1, 2, 3, 5, 6}}
    spec.local_tz = "UTC"            # no DST at all -> times drift -> warning
    assert base.tz_drift_warning(spec, 2026)


def test_os_local_conversion_runs(spec):
    """Without a pinned zone the OS local rules are used (any result shape is fine)."""
    out = base.local_triggers(spec, date(2026, 11, 29))
    assert sum(len(d) for d in out.values()) == 6


def test_windows_xml(spec, same_tz):
    x = windows.render(spec)
    doc = xml.dom.minidom.parseString(x.replace('encoding="UTF-16"', 'encoding="UTF-8"'))
    days = [n.tagName for n in doc.getElementsByTagName("DaysOfWeek")[0].childNodes]
    assert days == ["Monday", "Tuesday", "Wednesday", "Thursday", "Saturday", "Sunday"]
    assert "T00:01:00</StartBoundary>" in x and "<WakeToRun>true</WakeToRun>" in x
    assert "<LogonType>InteractiveToken</LogonType>" in x
    assert "<LogonType>Password</LogonType>" in windows.render(spec, logged_off=True)


def test_macos_plist(spec, same_tz):
    d = plistlib.loads(macos.render(spec).encode())
    assert d["Label"] == "com.bot-playbypoint" and d["ProgramArguments"] == spec.command
    assert sorted(i["Weekday"] for i in d["StartCalendarInterval"]) == [0, 1, 2, 3, 4, 6]  # 0 = Sunday
    assert {(i["Hour"], i["Minute"]) for i in d["StartCalendarInterval"]} == {(0, 1)}


def test_systemd_units_use_club_zone(spec):
    service, timer = linux.render_units(spec)
    assert "OnCalendar=Mon,Tue,Wed,Thu,Sat,Sun *-*-* 00:01:00 America/New_York" in timer
    assert "ExecStart=/usr/bin/uv run --project" in service


def test_cron_block_and_strip(spec, same_tz):
    block = linux.render_cron(spec)
    assert "1 0 * * 0,1,2,3,4,6 cd " in block
    tab = "MAILTO=x\n" + block + "5 5 * * * other\n"
    assert linux._strip_block(tab, spec.name) == "MAILTO=x\n5 5 * * * other\n"
