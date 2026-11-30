from datetime import date, datetime

import pytest

from pbp_bot.schedule import card_labels, next_runs, plan_all, plan_for, program_for_target, run_weekdays

# Week of Nov 2026: Sat 7, Sun 8, Mon 9 ... Fri 13  (example profile: morning Mon-Fri, weekend Sat)
@pytest.mark.parametrize("run,prog,target", [
    (date(2026, 11, 7), "morning", date(2026, 11, 9)),    # Sat -> Mon
    (date(2026, 11, 8), "morning", date(2026, 11, 10)),   # Sun -> Tue
    (date(2026, 11, 9), "morning", date(2026, 11, 11)),   # Mon -> Wed
    (date(2026, 11, 10), "morning", date(2026, 11, 12)),  # Tue -> Thu
    (date(2026, 11, 11), "morning", date(2026, 11, 13)),  # Wed -> Fri
    (date(2026, 11, 12), "weekend", date(2026, 11, 14)),  # Thu -> Sat
])
def test_plan(cfg, run, prog, target):
    p, t = plan_for(cfg, run)
    assert (p.key, t) == (prog, target)
    assert t.weekday() < 5 if prog == "morning" else t.weekday() == 5


def test_friday_nothing(cfg):
    assert plan_for(cfg, date(2026, 11, 13)) is None


def test_month_rollover(cfg):
    p, t = plan_for(cfg, date(2026, 11, 29))  # Sun -> Tue Dec 1
    assert t == date(2026, 12, 1)
    assert card_labels(t) == ("December 2026", "Tue 01")


def test_program_for_override_date(cfg):
    assert program_for_target(cfg, date(2026, 11, 14)).key == "weekend"
    assert program_for_target(cfg, date(2026, 11, 16)).key == "morning"
    with pytest.raises(SystemExit):
        program_for_target(cfg, date(2026, 11, 15))  # Sunday: no program


def test_run_weekdays_match_legacy_rule(cfg):
    assert run_weekdays(cfg) == [0, 1, 2, 3, 5, 6]  # every day except Friday


def test_disabled_program_is_skipped(cfg):
    from dataclasses import replace
    cfg.programs = tuple(replace(p, enabled=(p.key != "weekend")) for p in cfg.programs)
    assert plan_all(cfg, date(2026, 11, 12)) == []  # Thursday run had only the weekend program


def test_next_runs(cfg):
    now = datetime(2026, 11, 12, 12, 0, tzinfo=cfg.tz)  # Thu noon
    runs = next_runs(cfg, now, 3)
    assert [(r.strftime("%a %H:%M"), p.key, t.isoformat()) for r, p, t in runs] == [
        ("Sat 00:01", "morning", "2026-11-16"),            # Fri is skipped
        ("Sun 00:01", "morning", "2026-11-17"),
        ("Mon 00:01", "morning", "2026-11-18")]
    # Exactly at 00:00 Thursday the 00:01 run of the same day is still upcoming.
    first = next_runs(cfg, datetime(2026, 11, 12, 0, 0, tzinfo=cfg.tz), 1)[0]
    assert (first[0].day, first[1].key) == (12, "weekend")
