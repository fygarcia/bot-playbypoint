"""Configuration loading.

Where each setting comes from (first match wins):

  non-secret settings   environment variable  >  config.toml  >  .env file
  password / tokens     environment variable  >  OS keychain  >  .env file   (see credentials.py)

config.toml never holds secrets. It is found via --config, then PBP_CONFIG, then
./config.toml. If there is no config.toml but PBP_EMAIL is set (env or .env), the
bot runs in "legacy mode" with the bundled example profile
(examples/patch-reef-open-play.toml) so older env-only installs behave exactly as
before. Secrets are never logged and never appear in repr().

Booking profiles (several accounts, open-play and court reservations) are built in
profiles.py: the top-level tables are the "default" profile, [[profiles]] tables add
more, and PBP_PROFILES_FILE may name an extra TOML file holding only [[profiles]].
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from datetime import time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values

from . import credentials

# Repository root (…/bot-playbypoint) – the package lives in src/pbp_bot/.
PROJECT_DIR = Path(__file__).resolve().parents[2]
EXAMPLES_DIR = PROJECT_DIR / "examples"
LEGACY_PROFILE = EXAMPLES_DIR / "patch-reef-open-play.toml"

# Hard ceiling for the price guard even when paid bookings are explicitly enabled.
MAX_CHARGE_CEILING = Decimal("100.00")

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]  # index == date.weekday()


class ConfigError(SystemExit):
    """Raised for any invalid / missing setting. Exits the CLI with a clear message."""

    def __init__(self, msg: str):
        super().__init__(f"config error: {msg}")


# --------------------------------------------------------------------------- models
@dataclass(frozen=True)
class Program:
    """One PlayByPoint program (an open-play series) the bot may book."""

    key: str                      # short id used in logs/state, e.g. "morning"
    url: str                      # full program page URL
    target_weekdays: frozenset    # weekdays (0=Mon) of the sessions to book
    name: str = ""
    enabled: bool = True


@dataclass
class Config:
    # account
    email: str
    password: str = field(repr=False, default="")          # never in repr/logs
    password_source: str = "missing"                       # env / keychain / .env / missing
    player_name: str = ""
    # club / site
    site_url: str = "https://app.playbypoint.com"
    timezone: str = "America/New_York"
    book_button_text: str = "BOOK THIS OPEN PLAY"
    programs: tuple = ()
    # booking timing (club local time)
    booking_time: str = "00:01"
    days_ahead: int = 2
    retry_until: str = "00:10"
    retry_seconds: int = 20
    # safety
    max_charge: Decimal = Decimal("0.00")
    allow_paid_bookings: bool = False
    # notify
    telegram_token: str = field(repr=False, default="")
    telegram_chat_id: str = ""
    # files
    data_dir: Path = Path(".")
    config_path: Path | None = None
    env_file: Path | None = None
    task_name: str = "bot-playbypoint"
    legacy: bool = False
    env_file_private: bool | None = None  # False = .env readable by others (POSIX)
    profiles: tuple = field(default=(), repr=False)  # profiles.Profile, default one first
    profiles_file: Path | None = None               # PBP_PROFILES_FILE, if used

    # ---- derived paths -----------------------------------------------------
    @property
    def screenshots(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def captures(self) -> Path:
        return self.data_dir / "captures"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state" / "booked.json"

    @property
    def history_file(self) -> Path:
        return self.data_dir / "state" / "runs.json"

    @property
    def status_file(self) -> Path:
        return self.data_dir / "STATUS.md"

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def sign_in_url(self) -> str:
        return self.site_url.rstrip("/") + "/users/sign_in"

    def enabled_programs(self) -> list[Program]:
        return [p for p in self.programs if p.enabled]

    def program(self, key: str) -> Program:
        for p in self.programs:
            if p.key == key:
                return p
        raise ConfigError(f"unknown program {key!r} (known: {', '.join(p.key for p in self.programs)})")

    def enabled_profiles(self) -> list:
        return [p for p in self.profiles if p.enabled]

    def profile(self, name: str):
        for p in self.profiles:
            if p.name == name:
                return p
        raise ConfigError(f"unknown profile {name!r} (known: {', '.join(p.name for p in self.profiles) or 'none'})")


# --------------------------------------------------------------------------- parsing helpers
def parse_hhmm(value: str, what: str) -> time:
    try:
        hh, mm = str(value).split(":")
        return time(int(hh), int(mm))
    except (ValueError, TypeError):
        raise ConfigError(f"{what} must be HH:MM (24h), got {value!r}") from None


def parse_weekdays(values) -> frozenset:
    """['Mon','tue','Sat'] or 'Mon-Fri' or ['mon-fri','sat'] -> {0,1,2,3,4,5}."""
    if isinstance(values, str):
        values = [v for v in values.replace(" ", "").split(",") if v]
    out: set[int] = set()
    for v in values:
        v = str(v).strip().lower()
        if "-" in v:
            a, b = (x[:3] for x in v.split("-", 1))
            if a not in WEEKDAYS or b not in WEEKDAYS:
                raise ConfigError(f"bad weekday range {v!r}")
            i, j = WEEKDAYS.index(a), WEEKDAYS.index(b)
            out.update(range(i, j + 1) if i <= j else [*range(i, 7), *range(0, j + 1)])
        else:
            if v[:3] not in WEEKDAYS:
                raise ConfigError(f"bad weekday {v!r} (use Mon..Sun)")
            out.add(WEEKDAYS.index(v[:3]))
    if not out:
        raise ConfigError("target_weekdays is empty")
    return frozenset(out)


def parse_safety(max_charge, allow_paid) -> tuple[Decimal, bool]:
    """Validate the price guard. Raising it above $0.00 must be a deliberate, two-key act."""
    try:
        mc = Decimal(str(max_charge))
    except InvalidOperation:
        raise ConfigError(f"safety.max_charge must be a number like \"0.00\", got {max_charge!r}") from None
    if mc < 0:
        raise ConfigError("safety.max_charge cannot be negative")
    if mc > 0 and allow_paid is not True:
        raise ConfigError(
            f"safety.max_charge = {mc} would allow PAID bookings. This needs BOTH "
            "max_charge > 0 AND allow_paid_bookings = true in [safety]. Refusing to run.")
    if mc > MAX_CHARGE_CEILING:
        raise ConfigError(f"safety.max_charge {mc} is above the hard ceiling {MAX_CHARGE_CEILING}")
    return mc, bool(allow_paid) and mc > 0


_ALLOWED = {
    "account": {"email", "player_name"},
    "club": {"site_url", "timezone", "book_button_text"},
    "booking": {"booking_time", "days_ahead", "retry_until", "retry_seconds"},
    "programs": None,  # list, checked separately
    "profiles": None,  # list, checked in profiles.parse_profile
    "safety": {"max_charge", "allow_paid_bookings"},
    "notify": {"telegram_chat_id"},
    "paths": {"data_dir"},
    "scheduler": {"task_name"},
}
_PROGRAM_KEYS = {"key", "name", "url", "target_weekdays", "enabled"}


def _check_keys(doc: dict, src: Path) -> None:
    """Unknown keys are errors: a typo like 'max_charg' must never be silently ignored."""
    for section, body in doc.items():
        if section not in _ALLOWED:
            raise ConfigError(f"{src}: unknown section [{section}]")
        allowed = _ALLOWED[section]
        if allowed is None:
            continue
        if not isinstance(body, dict):
            raise ConfigError(f"{src}: [{section}] must be a table")
        bad = set(body) - allowed
        if bad:
            raise ConfigError(f"{src}: unknown key(s) in [{section}]: {', '.join(sorted(bad))}")
    for key in ("programs", "profiles"):
        if not isinstance(doc.get(key, []), list):
            raise ConfigError(f"{src}: {key} must be [[{key}]] tables")
    for p in doc.get("programs", []):
        bad = set(p) - _PROGRAM_KEYS
        if bad:
            raise ConfigError(f"{src}: unknown key(s) in [[programs]]: {', '.join(sorted(bad))}")


def read_toml(path: Path) -> dict:
    try:
        with open(path, "rb") as f:
            doc = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"{path}: {e}") from None
    _check_keys(doc, path)
    return doc


def parse_programs(items: list) -> tuple:
    progs, seen = [], set()
    for i, p in enumerate(items or []):
        key = str(p.get("key", "")).strip()
        url = str(p.get("url", "")).strip()
        if not key or not url:
            raise ConfigError(f"programs[{i}] needs key and url")
        if key in seen:
            raise ConfigError(f"duplicate program key {key!r}")
        if not url.startswith("https://"):
            raise ConfigError(f"program {key!r}: url must start with https://")
        seen.add(key)
        progs.append(Program(key=key, url=url, name=str(p.get("name", key)),
                             target_weekdays=parse_weekdays(p.get("target_weekdays", [])),
                             enabled=bool(p.get("enabled", True))))
    return tuple(progs)


# --------------------------------------------------------------------------- loading
def find_config_file(explicit: str | None = None) -> Path | None:
    for cand in (explicit, os.environ.get("PBP_CONFIG"), "config.toml"):
        if cand and Path(cand).is_file():
            return Path(cand).resolve()
        if cand and cand is explicit:
            raise ConfigError(f"config file not found: {cand}")
    return None


def load_config(env_file: str | None = None, config_file: str | None = None,
                *, need_secrets: bool = True) -> Config:
    """Build the Config. With need_secrets=True a missing email/password is fatal."""
    cfg_path = find_config_file(config_file)
    base_dir = cfg_path.parent if cfg_path else Path(".")
    env_path = Path(env_file or os.environ.get("PBP_ENV_FILE") or base_dir / ".env")
    dot = {k: v for k, v in dotenv_values(env_path).items() if v} if env_path.is_file() else {}

    def env_or_dot(*names: str) -> str:
        for n in names:
            if os.environ.get(n):
                return os.environ[n]
        for n in names:
            if dot.get(n):
                return dot[n]
        return ""

    def setting(env_names: tuple, toml_value) -> str:
        """env > config.toml > .env for non-secret settings."""
        for n in env_names:
            if os.environ.get(n):
                return os.environ[n]
        if toml_value not in (None, ""):
            return str(toml_value)
        for n in env_names:
            if dot.get(n):
                return dot[n]
        return ""

    # Optional extra [[profiles]] file (works with or without config.toml).
    prof_raw = env_or_dot("PBP_PROFILES_FILE")
    prof_path = Path(prof_raw).resolve() if prof_raw else None
    if prof_path and not prof_path.is_file():
        raise ConfigError(f"PBP_PROFILES_FILE not found: {prof_path}")
    extra = read_toml(prof_path) if prof_path else {}
    if set(extra) - {"profiles"}:
        raise ConfigError(f"{prof_path}: may only contain [[profiles]] tables")

    legacy = False
    if cfg_path:
        doc = read_toml(cfg_path)
    elif env_or_dot("PBP_EMAIL", "PLAYBYPOINT_EMAIL"):
        legacy = True  # env-only install from before config.toml existed
        doc = read_toml(LEGACY_PROFILE)
    else:
        if need_secrets and not extra.get("profiles"):
            raise ConfigError("no config.toml found. Run:  uv run pbp-bot init")
        doc = {}

    acc, club, bk = doc.get("account", {}), doc.get("club", {}), doc.get("booking", {})
    safety, notify = doc.get("safety", {}), doc.get("notify", {})

    email = setting(("PBP_EMAIL", "PLAYBYPOINT_EMAIL"), acc.get("email"))
    data_dir_raw = setting(("PBP_DATA_DIR",), doc.get("paths", {}).get("data_dir"))
    data_dir = Path(data_dir_raw) if data_dir_raw else base_dir
    if cfg_path and not data_dir.is_absolute() and not os.environ.get("PBP_DATA_DIR"):
        data_dir = base_dir / data_dir  # relative to the config file, not the cwd

    max_charge, allow_paid = parse_safety(safety.get("max_charge", "0.00"),
                                          safety.get("allow_paid_bookings", False))
    pw, pw_src = credentials.resolve_password(email, dot)
    tg_token, _ = credentials.resolve_telegram_token(dot)

    cfg = Config(
        email=email,
        password=pw,
        password_source=pw_src,
        player_name=setting(("PBP_PLAYER_NAME",), acc.get("player_name")),
        site_url=str(club.get("site_url", "https://app.playbypoint.com")),
        timezone=str(club.get("timezone", "America/New_York")),
        book_button_text=str(club.get("book_button_text", "BOOK THIS OPEN PLAY")),
        programs=parse_programs(doc.get("programs", [])),
        booking_time=str(bk.get("booking_time", "00:01")),
        days_ahead=int(bk.get("days_ahead", 2)),
        retry_until=str(bk.get("retry_until", "00:10")),
        retry_seconds=int(bk.get("retry_seconds", 20)),
        max_charge=max_charge,
        allow_paid_bookings=allow_paid,
        telegram_token=tg_token,
        telegram_chat_id=setting(("TELEGRAM_CHAT_ID",), notify.get("telegram_chat_id")),
        data_dir=data_dir,
        config_path=cfg_path,
        env_file=env_path,
        task_name=str(doc.get("scheduler", {}).get("task_name", "bot-playbypoint")),
        legacy=legacy,
        env_file_private=credentials.env_file_is_private(env_path) if dot else None,
    )
    validate(cfg)
    from .profiles import build_profiles  # noqa: PLC0415 - profiles.py imports this module
    cfg.profiles = build_profiles(cfg, list(doc.get("profiles", [])) + list(extra.get("profiles", [])),
                                  env_or_dot, dot)
    cfg.profiles_file = prof_path
    if need_secrets:
        enabled = cfg.enabled_profiles()
        # Fatal only when NO enabled profile can sign in (the original single-account
        # behaviour). With several profiles, one missing login is reported per profile
        # at run time (RESULT ERROR) so it never blocks the other accounts.
        if not enabled or not any(p.has_credentials() for p in enabled):
            raise ConfigError("account email or password missing. Set the email in config.toml "
                              "and store the password with:  uv run pbp-bot set-password")
    return cfg


def validate(cfg: Config) -> None:
    try:
        ZoneInfo(cfg.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"club.timezone {cfg.timezone!r} is not a valid IANA zone") from None
    start = parse_hhmm(cfg.booking_time, "booking.booking_time")
    until = parse_hhmm(cfg.retry_until, "booking.retry_until")
    if until < start:
        raise ConfigError("booking.retry_until must be later the same day than booking_time")
    if not 0 <= cfg.days_ahead <= 30:
        raise ConfigError("booking.days_ahead must be between 0 and 30")
    if not 5 <= cfg.retry_seconds <= 600:
        raise ConfigError("booking.retry_seconds must be between 5 and 600")
    if not cfg.site_url.startswith("https://"):
        raise ConfigError("club.site_url must start with https://")
