"""Pure date/program logic: which program to book and for which date.

Rules (STEPS.md):
  * Sat, Sun, Mon, Tue, Wed at 00:01 ET -> Morning Open Play, date = today + 2
    (Sat->Mon, Sun->Tue, Mon->Wed, Tue->Thu, Wed->Fri)
  * Thu at 00:01 ET -> Weekend Open Play, date = Saturday (today + 2)
  * Fri -> nothing to book.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
BASE = "https://app.playbypoint.com/programs/"


@dataclass(frozen=True)
class Program:
    key: str
    slug: str

    @property
    def url(self) -> str:
        return BASE + self.slug


PROGRAMS = {
    "morning": Program("morning", "morning-open-play-mon-fri-7-30am-12pm"),
    "weekend": Program("weekend", "weekend-open-play-7-30am-1pm"),
}

# weekday() of the *run* day -> program key. Mon=0 ... Sun=6.
RUN_DAY_PROGRAM = {5: "morning", 6: "morning", 0: "morning", 1: "morning", 2: "morning", 3: "weekend"}
DAYS_AHEAD = 2


def now_et() -> datetime:
    return datetime.now(ET)


def plan_for(run_day: date) -> tuple[Program, date] | None:
    """Return (program, target date) for a run on `run_day`, or None if nothing to book."""
    key = RUN_DAY_PROGRAM.get(run_day.weekday())
    if key is None:
        return None
    return PROGRAMS[key], run_day + timedelta(days=DAYS_AHEAD)


def program_for_target(target: date) -> Program:
    """Infer the program from a target date (used with --date override): Sat/Sun -> weekend."""
    return PROGRAMS["weekend" if target.weekday() >= 5 else "morning"]


def card_labels(target: date) -> tuple[str, str]:
    """Labels used by the site's date step: month header 'November 2026' and card name 'Mon 09'."""
    return target.strftime("%B %Y"), target.strftime("%a %d")
