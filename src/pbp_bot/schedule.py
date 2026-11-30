"""Pure date/program logic: which program(s) to book, for which date, and when runs happen.

Driven entirely by config:
  * each enabled program lists the weekdays of the sessions you want (target_weekdays);
  * the bot runs `days_ahead` days before each target day, at `booking_time` club time.

Example (days_ahead=2, morning=Mon-Fri, weekend=Sat):
  Sat/Sun/Mon/Tue/Wed runs -> morning session two days later; Thu run -> weekend (Sat);
  Fri run -> nothing (no program targets Sunday).

Profiles (profiles.py) each carry their own days_ahead / weekdays, so one run may book
for several accounts: e.g. a court profile with days_ahead=4, weekdays=[Wed] and
booking_time 07:00 (Lotus) reserves the court on Saturday 07:00 for the following
Wednesday, while an open-play profile keeps its 00:01 run (see due_plans).
The plain plan_all / plan_for / program_for_target functions keep working on the
top-level (default profile) programs exactly as before.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .config import Config, Program, parse_hhmm

ET = ZoneInfo("America/New_York")  # kept for backward compatibility of imports


def now_in(cfg: Config) -> datetime:
    """Current time in the club's timezone (run days are club days, not PC days)."""
    return datetime.now(cfg.tz)


def plan_all(cfg: Config, run_day: date) -> list[tuple[Program, date]]:
    """Every (program, target date) to book on a run on `run_day` (may be empty)."""
    target = run_day + timedelta(days=cfg.days_ahead)
    return [(p, target) for p in cfg.enabled_programs() if target.weekday() in p.target_weekdays]


def plan_for(cfg: Config, run_day: date) -> tuple[Program, date] | None:
    """First (program, target) for `run_day`, or None if nothing to book."""
    plans = plan_all(cfg, run_day)
    return plans[0] if plans else None


def program_for_target(cfg: Config, target: date) -> Program:
    """Program to use with a --date override: the enabled program that serves that weekday."""
    for p in cfg.enabled_programs():
        if target.weekday() in p.target_weekdays:
            return p
    raise SystemExit(f"no enabled program books {target:%A}s; pass --program explicitly")


def _program_run_weekdays(cfg: Config) -> set[int]:
    return {(w - cfg.days_ahead) % 7 for p in cfg.enabled_programs() for w in p.target_weekdays}


def _profiles(cfg: Config) -> list:
    """Enabled profiles; a hand-built Config without profiles acts as the default one."""
    if cfg.profiles:
        return cfg.enabled_profiles()
    from .profiles import default_profile  # noqa: PLC0415
    return [default_profile(cfg)] if cfg.programs else []


def profile_run_weekdays(prof) -> set[int]:
    if prof.kind == "court":
        return {(w - prof.cfg.days_ahead) % 7 for w in prof.court.weekdays}
    return _program_run_weekdays(prof.cfg)


def run_weekdays(cfg: Config) -> list[int]:
    """Club-time weekdays (0=Mon) on which the scheduler must start the bot (all profiles)."""
    days: set[int] = set()
    for prof in _profiles(cfg):
        days |= profile_run_weekdays(prof)
    return sorted(days)


def run_slots(cfg: Config) -> dict[str, list[int]]:
    """{booking_time 'HH:MM': sorted club weekdays} the OS scheduler must fire at.

    Profiles may use different booking times (e.g. open play at 00:01, Lotus courts at
    07:00); each time only fires on the weekdays a profile with that time really runs.
    """
    slots: dict[str, set[int]] = {}
    for prof in _profiles(cfg):
        days = profile_run_weekdays(prof)
        if days:
            hhmm = parse_hhmm(prof.cfg.booking_time, "booking_time").strftime("%H:%M")
            slots.setdefault(hhmm, set()).update(days)
    return {t: sorted(d) for t, d in sorted(slots.items())}


# --------------------------------------------------------------------------- profile plans
@dataclass(frozen=True)
class Plan:
    """One booking to attempt: a profile, what (program or court) and the target date."""

    profile: object               # profiles.Profile
    key: str                      # program key (open play) or profile name (court)
    target: date
    program: Program | None = None

    @property
    def label(self) -> str:
        """Short id for logs/status: 'morning' (default profile) or 'partner/partner'."""
        return self.key if self.profile.is_default else f"{self.profile.name}/{self.key}"

    @property
    def state_key(self) -> str:
        """Key in state/booked.json; the default profile keeps its original keys."""
        return self.label


def plan_profile(prof, run_day: date) -> list[Plan]:
    """What `prof` books on a run on `run_day` (its own days_ahead / weekdays)."""
    if prof.kind == "court":
        target = run_day + timedelta(days=prof.cfg.days_ahead)
        return [Plan(prof, prof.name, target)] if target.weekday() in prof.court.weekdays else []
    return [Plan(prof, p.key, t, p) for p, t in plan_all(prof.cfg, run_day)]


def plan_profiles(cfg: Config, run_day: date, only: str | None = None) -> list[Plan]:
    """Every plan of every enabled profile (or only profile `only`) for `run_day`."""
    profs = [cfg.profile(only)] if only else _profiles(cfg)
    return [pl for prof in profs for pl in plan_profile(prof, run_day)]


def plan_for_date(cfg: Config, target: date, profile: str | None = None,
                  program: str | None = None) -> Plan:
    """The plan for a --date override (manual dry-runs)."""
    if profile and cfg.profile(profile).kind == "court":
        return Plan(cfg.profile(profile), profile, target)  # any date: manual test
    prof = cfg.profile(profile) if profile else None
    if prof is None and cfg.profiles and not any(p.is_default for p in cfg.profiles):
        raise SystemExit("no default profile; pass --profile NAME")
    if prof is None:
        from .profiles import default_profile  # noqa: PLC0415
        prof = next((p for p in cfg.profiles if p.is_default), None) or default_profile(cfg)
    pc = prof.cfg
    p = pc.program(program) if program else program_for_target(pc, target)
    return Plan(prof, p.key, target, p)


def next_runs(cfg: Config, now: datetime, count: int = 7) -> list[tuple[datetime, Plan, date]]:
    """The next `count` scheduled bookings: (run datetime in club tz, plan, target date).

    Each profile uses its own booking_time; plan.key is the program key / profile name.
    """
    now = now.astimezone(cfg.tz)
    out: list[tuple[datetime, Plan, date]] = []
    day = now.date()
    for _ in range(60):  # look ahead up to ~2 months; plenty for any weekly rule
        for prof in _profiles(cfg):
            t = parse_hhmm(prof.cfg.booking_time, "booking_time")
            run_at = datetime(day.year, day.month, day.day, t.hour, t.minute, tzinfo=cfg.tz)
            if run_at > now:
                out.extend((run_at, pl, pl.target) for pl in plan_profile(prof, day))
        if len(out) >= count:
            break
        day += timedelta(days=1)
    out.sort(key=lambda r: r[0])  # stable: same time keeps profile order
    return out[:count]


# --------------------------------------------------------------------------- run windows
EARLY_GRACE = timedelta(minutes=2)  # a timer that fires a little early still counts as due


def booking_window(prof, now: datetime) -> tuple[datetime, datetime]:
    """(opens, closes) of `prof`'s booking window on now's club day.

    opens = booking_time minus EARLY_GRACE, closes = retry_until (club timezone).
    """
    now = now.astimezone(prof.cfg.tz)
    t0 = parse_hhmm(prof.cfg.booking_time, "booking_time")
    t1 = parse_hhmm(prof.cfg.retry_until, "retry_until")
    day = now.replace(second=0, microsecond=0)
    opens = day.replace(hour=t0.hour, minute=t0.minute) - EARLY_GRACE
    closes = day.replace(hour=t1.hour, minute=t1.minute)
    return opens, closes


def window_state(prof, now: datetime) -> str:
    """'before' (booking_time not reached), 'open' (inside the retry window) or 'after'."""
    opens, closes = booking_window(prof, now)
    if now < opens:
        return "before"
    return "open" if now < closes else "after"


def due_plans(plans: list[Plan], now: datetime) -> tuple[list[Plan], list[tuple[Plan, str]]]:
    """Split a scheduled run's plans into (due, [(skipped plan, reason)]).

    One OS timer may fire at several times (e.g. 00:01 for an open-play profile and
    07:00 for a court profile), and every firing plans all profiles for the day, so:
      * a profile whose booking_time has not come yet is skipped (never sits in the
        browser for hours waiting for its window);
      * when some profile's window is open right now, profiles whose window already
        closed are skipped too (that firing belongs to the other profile);
      * otherwise (nothing open: e.g. a manual daytime `pbp-bot run`) profiles past
        their window keep the old behaviour: one attempt each.
    Callers skip this filter for --date / --until runs (manual tests at any hour).
    """
    states = [(pl, window_state(pl.profile, now)) for pl in plans]
    any_open = any(st == "open" for _, st in states)
    due, skipped = [], []
    for pl, st in states:
        if st == "before":
            skipped.append((pl, f"booking opens at {pl.profile.cfg.booking_time}"))
        elif st == "after" and any_open:
            skipped.append((pl, f"window {pl.profile.cfg.booking_time}-{pl.profile.cfg.retry_until} "
                                "already closed; this run is for another profile"))
        else:
            due.append(pl)
    return due, skipped


def card_labels(target: date) -> tuple[str, str]:
    """Labels used by the site's date step: month header 'November 2026' and card name 'Mon 09'."""
    months = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]
    days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    # Built by hand (not strftime) so a non-English OS locale can never change the labels.
    return f"{months[target.month - 1]} {target.year}", f"{days[target.weekday()]} {target.day:02d}"
