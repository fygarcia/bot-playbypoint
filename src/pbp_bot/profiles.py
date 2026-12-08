"""Booking profiles: one PlayByPoint ACCOUNT + what to book for it.

Two kinds:
  open_play  register a player for open-play program sessions (the original bot).
  court      reserve a court at a facility: weekday, start-end, court preference list,
             guest players (e.g. every Wed 17:00-18:00, Pickleball 1 else 3, +1 guest).

The top-level [account] / [[programs]] / [booking] tables of config.toml (or the legacy
env-only setup: PBP_EMAIL / PLAYBYPOINT_EMAIL, PBP_PASSWORD / PLAYBYPOINT_PASSWORD,
PBP_PLAYER_NAME) are the implicit profile named "default" - unchanged behaviour.
More profiles come from [[profiles]] tables, in config.toml and/or in the extra file
named by PBP_PROFILES_FILE (handy for a server that runs in env-only legacy mode).

Credentials per profile come from environment variables (names configurable, default
PBP_<NAME>_EMAIL / PBP_<NAME>_PASSWORD), then the OS keychain (keyed by the email),
then the .env file. Secrets are never logged and never appear in repr().
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from datetime import time

from . import credentials
from .config import Config, ConfigError, Program, parse_hhmm, parse_weekdays, validate

DEFAULT = "default"                      # name of the implicit top-level profile
KINDS = ("open_play", "court")
_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

COMMON_KEYS = {"name", "kind", "enabled", "email", "email_env", "password_env",
               "days_ahead", "booking_time", "retry_until", "retry_seconds"}
OPEN_PLAY_KEYS = {"player_name", "url", "program_name", "target_weekdays", "book_button_text"}
COURT_KEYS = {"facility", "sport", "weekdays", "start", "end", "courts", "guests", "bookings_url",
              "fallback_any_court"}
PROFILE_KEYS = COMMON_KEYS | OPEN_PLAY_KEYS | COURT_KEYS


@dataclass(frozen=True)
class CourtSpec:
    """What a court profile books. Times are club local time."""

    facility: str              # slug: https://app.playbypoint.com/book/<facility>
    sport: str                 # the 'Select Type' button, e.g. "Pickleball"
    weekdays: frozenset        # weekdays (0=Mon) of the reservations
    start: time
    end: time
    courts: tuple              # preference order, e.g. ("Pickleball 1", "Pickleball 3")
    guests: tuple = ()         # guest player names added next to the account holder
    bookings_url: str = ""     # page listing the account's bookings ("" = site default)
    fallback_any_court: bool = False  # True: when no preferred court is listed, take any other listed court

    @property
    def players(self) -> int:
        return 1 + len(self.guests)  # account holder + guests


@dataclass
class Profile:
    name: str
    kind: str                                  # open_play | court
    cfg: Config = field(repr=False)            # per-profile view: account, timing, programs
    court: CourtSpec | None = None
    enabled: bool = True
    email_env: str = ""
    password_env: str = ""

    @property
    def is_default(self) -> bool:
        return self.name == DEFAULT

    def booking_url(self) -> str:
        return f"{self.cfg.site_url.rstrip('/')}/book/{self.court.facility}"

    def bookings_url(self) -> str:
        """The page listing the account's bookings: what the sidebar 'Bookings' button opens
        (verified live Dec 5 2026), unless the profile names another page."""
        return self.court.bookings_url or f"{self.cfg.site_url.rstrip('/')}/account/reservations"

    def bookings_urls(self) -> list:
        """Pages to try, in order, for the bookings check: the main one, then (only when the
        profile did not set its own URL) the club home page with its 'My Bookings' section."""
        urls = [self.bookings_url()]
        if not self.court.bookings_url:
            urls.append(f"{self.cfg.site_url.rstrip('/')}/play")
        return urls

    def has_credentials(self) -> bool:
        return bool(self.cfg.email and self.cfg.password)


def env_names(name: str) -> tuple[str, str]:
    """Default credential env var names: 'my-court' -> PBP_MY_COURT_EMAIL / _PASSWORD."""
    base = "PBP_" + re.sub(r"[^A-Z0-9]", "_", name.upper())
    return f"{base}_EMAIL", f"{base}_PASSWORD"


def _str_list(value, what: str) -> tuple:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{what} must be a list of non-empty strings")
    return tuple(v.strip() for v in value)


def default_profile(cfg: Config) -> Profile:
    """The top-level account/programs as a profile. Its cfg IS the main config object."""
    return Profile(name=DEFAULT, kind="open_play", cfg=cfg, enabled=True,
                   email_env="PBP_EMAIL", password_env="PBP_PASSWORD")


def parse_profile(raw: dict, base: Config, env_value, dot: dict) -> Profile:
    """Build one [[profiles]] entry. env_value(name) reads env > .env (non-secret)."""
    bad = set(raw) - PROFILE_KEYS
    if bad:
        raise ConfigError(f"unknown key(s) in [[profiles]]: {', '.join(sorted(bad))}")
    name = str(raw.get("name", "")).strip().lower()
    if not _NAME.match(name) or name == DEFAULT:
        raise ConfigError(f"profile name {name!r} must be 1-32 chars a-z 0-9 - _ (and not 'default')")
    kind = str(raw.get("kind", "")).strip()
    if kind not in KINDS:
        raise ConfigError(f"profile {name!r}: kind must be one of {', '.join(KINDS)}")
    other = (OPEN_PLAY_KEYS if kind == "court" else COURT_KEYS) & set(raw)
    if other:
        raise ConfigError(f"profile {name!r} ({kind}): key(s) not used by this kind: {', '.join(sorted(other))}")

    d_email, d_pw = env_names(name)
    email_env = str(raw.get("email_env") or d_email)
    password_env = str(raw.get("password_env") or d_pw)
    # Email: env var > config value > .env. Password: env > keychain(email) > .env.
    email = env_value(email_env) or str(raw.get("email") or "")
    pw, pw_src = credentials.resolve_secret((password_env,), email, dot)

    view = replace(
        base, email=email, password=pw, password_source=pw_src, profiles=(),
        days_ahead=int(raw.get("days_ahead", base.days_ahead)),
        booking_time=str(raw.get("booking_time", base.booking_time)),
        retry_until=str(raw.get("retry_until", base.retry_until)),
        retry_seconds=int(raw.get("retry_seconds", base.retry_seconds)),
        player_name="", programs=())
    court = None
    if kind == "open_play":
        url = str(raw.get("url", "")).strip()
        if not url.startswith("https://"):
            raise ConfigError(f"profile {name!r}: url must be the program page (https://...)")
        prog = Program(key=name, url=url, name=str(raw.get("program_name", name)),
                       target_weekdays=parse_weekdays(raw.get("target_weekdays", [])))
        view = replace(view, player_name=str(raw.get("player_name", "")).strip(), programs=(prog,),
                       book_button_text=str(raw.get("book_button_text", base.book_button_text)))
    else:
        court = parse_court(name, raw)
    try:
        validate(view)
    except ConfigError as e:
        raise ConfigError(f"profile {name!r}: {str(e.code).removeprefix('config error: ')}") from None
    return Profile(name=name, kind=kind, cfg=view, court=court,
                   enabled=bool(raw.get("enabled", True)),
                   email_env=email_env, password_env=password_env)


def parse_court(name: str, raw: dict) -> CourtSpec:
    facility = str(raw.get("facility", "")).strip()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", facility):
        raise ConfigError(f"profile {name!r}: facility must be the slug from /book/<slug>, got {facility!r}")
    start = parse_hhmm(raw.get("start", ""), f"profile {name!r} start")
    end = parse_hhmm(raw.get("end", ""), f"profile {name!r} end")
    from .court.parsing import needed_slots  # noqa: PLC0415 - avoid an import cycle
    try:
        needed_slots(start, end)
    except ValueError as e:
        raise ConfigError(f"profile {name!r}: {e}") from None
    courts = _str_list(raw.get("courts", []), f"profile {name!r} courts")
    if not courts:
        raise ConfigError(f"profile {name!r}: courts needs at least one court, e.g. [\"Pickleball 1\"]")
    guests = _str_list(raw.get("guests", []), f"profile {name!r} guests") if raw.get("guests") else ()
    if len(guests) > 3:
        raise ConfigError(f"profile {name!r}: at most 3 guests (the site allows 4 players)")
    url = str(raw.get("bookings_url", "")).strip()
    if url and not url.startswith("https://"):
        raise ConfigError(f"profile {name!r}: bookings_url must start with https://")
    fallback = raw.get("fallback_any_court", False)
    if not isinstance(fallback, bool):
        raise ConfigError(f"profile {name!r}: fallback_any_court must be true or false")
    return CourtSpec(facility=facility, sport=str(raw.get("sport", "Pickleball")).strip(),
                     weekdays=parse_weekdays(raw.get("weekdays", [])), start=start, end=end,
                     courts=courts, guests=guests, bookings_url=url, fallback_any_court=fallback)


def build_profiles(cfg: Config, raw_profiles: list, env_value, dot: dict) -> tuple:
    """All profiles: the default one (when it has programs) followed by [[profiles]]."""
    out = [default_profile(cfg)] if cfg.programs else []
    seen = {p.name for p in out}
    for raw in raw_profiles:
        if not isinstance(raw, dict):
            raise ConfigError("[[profiles]] entries must be tables")
        prof = parse_profile(raw, cfg, env_value, dot)
        if prof.name in seen:
            raise ConfigError(f"duplicate profile name {prof.name!r}")
        seen.add(prof.name)
        out.append(prof)
    return tuple(out)
