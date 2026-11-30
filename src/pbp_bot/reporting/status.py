"""At-a-glance status report (`pbp-bot status` and data_dir/STATUS.md).

Shows: overall health, what is enabled, the schedule and next runs, whether the OS
scheduler entry is really installed, credentials *source* (never the value), the
last run / last success, and recent errors.
"""
from __future__ import annotations

from datetime import datetime

from .. import credentials
from ..config import WEEKDAYS, Config
from ..schedule import next_runs, run_weekdays
from ..scheduler.base import SchedState
from .history import RunRecord

DAY = [d.capitalize() for d in WEEKDAYS]


def _days(ds) -> str:
    return ", ".join(DAY[d] for d in sorted(ds)) or "-"


def _run_line(r: RunRecord) -> str:
    what = f"{r.program} {r.target}".strip()
    return f"{r.started[:16].replace('T', ' ')} | {r.mode} | **{r.status}** | {what} | {r.detail}"


def health(cfg: Config, runs: list[RunRecord], sched: SchedState | None) -> tuple[str, list[str]]:
    """('OK' | 'ATTENTION', reasons)."""
    reasons = []
    if not cfg.config_path and not cfg.legacy:
        reasons.append("no config.toml - run `uv run pbp-bot init`")
    if cfg.password_source == "missing":
        reasons.append("no password stored - run `uv run pbp-bot set-password`")
    if not cfg.player_name:
        reasons.append("account.player_name is empty")
    if not cfg.enabled_programs():
        reasons.append("no enabled programs")
    if cfg.env_file_private is False:
        reasons.append(f"{cfg.env_file} is readable by other users - run: chmod 600 {cfg.env_file}")
    if sched is not None and not sched.installed:
        reasons.append("OS scheduler entry not installed - run `uv run pbp-bot schedule install`")
    if runs and not runs[-1].ok:
        reasons.append(f"last run ended {runs[-1].status}")
    return ("OK" if not reasons else "ATTENTION"), reasons


def render_status(cfg: Config, runs: list[RunRecord], sched: SchedState | None,
                  now: datetime, tz_warning: str | None = None) -> str:
    state, reasons = health(cfg, runs, sched)
    icon = "🟢" if state == "OK" else "🟠"
    L: list[str] = [f"# bot-playbypoint status {icon} {state}",
                    f"_Generated {now.astimezone(cfg.tz):%Y-%m-%d %H:%M %Z} (club time)_", ""]
    L += [f"- ⚠️ {r}" for r in reasons]
    if cfg.allow_paid_bookings:
        L.append(f"- ⚠️ PAID BOOKINGS ENABLED: price guard is ${cfg.max_charge:.2f}")
    if cfg.legacy:
        L.append("- ℹ️ legacy mode: no config.toml, using env vars + bundled example profile")
    if tz_warning:
        L.append(f"- ⚠️ {tz_warning}")
    L += ["", "## Setup",
          f"- Account: {cfg.email or '(not set)'} - player to select: {cfg.player_name or '(not set)'}",
          f"- Password: {cfg.password_source}"
          + (" (set)" if cfg.password_source != "missing" else "")
          + f" - keychain backend: {credentials.keyring_backend_name()}",
          f"- Club: {cfg.site_url} - timezone {cfg.timezone}",
          f"- Price guard: max ${cfg.max_charge:.2f} per booking"
          + (" (default: free only)" if not cfg.allow_paid_bookings else ""),
          f"- Notifications: {'Telegram' if cfg.telegram_token and cfg.telegram_chat_id else 'off'}",
          f"- Config: {cfg.config_path or ('(none - legacy mode)' if cfg.legacy else '(none)')}"
          f" - data: {cfg.data_dir.resolve()}",
          "", "## Programs"]
    for p in cfg.programs:
        L.append(f"- {'✅' if p.enabled else '⏸️'} `{p.key}` {p.name} - sessions on {_days(p.target_weekdays)}")
    L += ["", "## Schedule",
          f"- Runs at {cfg.booking_time} club time on {_days(run_weekdays(cfg))}, booking "
          f"{cfg.days_ahead} day(s) ahead; retries every {cfg.retry_seconds}s until {cfg.retry_until}"]
    if sched is None:
        L.append("- OS scheduler: not checked")
    else:
        L.append(f"- OS scheduler ({sched.backend}): {'✅ installed' if sched.installed else '❌ NOT installed'}"
                 f" - {sched.detail}" + (f" - next: {sched.next_run}" if sched.next_run else ""))
    L += ["", "### Next runs (computed)"]
    for run_at, p, tgt in next_runs(cfg, now, 7):
        L.append(f"- {run_at:%a %Y-%m-%d %H:%M} -> `{p.key}` for {tgt:%a %Y-%m-%d}")
    L += ["", "## Last runs"]
    if not runs:
        L.append("- no runs recorded yet")
    else:
        last = runs[-1]
        ok = next((r for r in reversed(runs) if r.status == "BOOKED"), None)
        L.append(f"- Last run: {_run_line(last)}")
        L.append(f"- Last booking: {_run_line(ok) if ok else 'none yet'}")
        errs = [r for r in runs if not r.ok][-5:]
        L += ["", "### Recent problems (last 5)"]
        L += [f"- {_run_line(r)}" for r in reversed(errs)] or ["- none"]
        L += ["", "### History (last 10)"]
        L += [f"- {_run_line(r)}" for r in reversed(runs[-10:])]
    L += ["", f"Log file: {(cfg.logs / 'pbp-bot.log').resolve()}"]
    return "\n".join(L) + "\n"
