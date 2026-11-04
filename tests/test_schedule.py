from datetime import date

import pytest

from pbp_bot.schedule import card_labels, plan_for, program_for_target

# Week of Nov 2026: Sat 7, Sun 8, Mon 9 ... Fri 13
@pytest.mark.parametrize("run,prog,target", [
    (date(2026, 11, 7), "morning", date(2026, 11, 9)),    # Sat -> Mon
    (date(2026, 11, 8), "morning", date(2026, 11, 10)),   # Sun -> Tue
    (date(2026, 11, 9), "morning", date(2026, 11, 11)),   # Mon -> Wed
    (date(2026, 11, 10), "morning", date(2026, 11, 12)),  # Tue -> Thu
    (date(2026, 11, 11), "morning", date(2026, 11, 13)),  # Wed -> Fri
    (date(2026, 11, 12), "weekend", date(2026, 11, 14)),  # Thu -> Sat
])
def test_plan(run, prog, target):
    p, t = plan_for(run)
    assert (p.key, t) == (prog, target)
    assert t.weekday() < 5 if prog == "morning" else t.weekday() == 5


def test_friday_nothing():
    assert plan_for(date(2026, 11, 13)) is None


def test_month_rollover():
    p, t = plan_for(date(2026, 11, 29))  # Sun -> Tue Dec 1
    assert t == date(2026, 12, 1)
    assert card_labels(t) == ("December 2026", "Tue 01")


def test_program_for_override_date():
    assert program_for_target(date(2026, 11, 14)).key == "weekend"
    assert program_for_target(date(2026, 11, 16)).key == "morning"
