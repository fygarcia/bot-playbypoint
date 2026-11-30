"""`pbp-bot run` (the default): book today's planned session(s) / court(s), with retries.

Flow: plan every enabled profile for today (or --profile / --date overrides) -> drop
profiles whose booking window is not open now (scheduled runs only; see
schedule.due_plans: one timer can fire at 00:01 for one profile and 07:00 for another)
-> take each profile's run lock -> local-state check -> attempt() each pending plan in turn
(round-robin, so one profile still waiting for its date to open never delays another)
until it is not retryable or that profile's retry deadline passes -> record
state/history -> notify. After all plans, STATUS.md is regenerated.

Every outcome is logged as one line (parsed by external monitors, format locked by a
test; `profile=` is appended at the very end):
    RESULT <STATUS> mode=<BOOK|DRY-RUN> program=<key> target=<YYYY-MM-DD> total=<..> attempts=<n> ... profile=<name>
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime

from ..config import load_config, parse_hhmm
from ..idempotency import LocalState
from ..notifier import make_notifier
from ..runlock import RunLock
from ..reporting.history import History, RunRecord
from ..reporting.logsetup import setup_logging
from ..schedule import Plan, due_plans, now_in, plan_for_date, plan_profiles
from .status_cmd import write_status_file

log = logging.getLogger("pbp")
OK_EXIT = {"BOOKED", "DRY_RUN_OK", "ALREADY_BOOKED"}


def add_parser(sub, common) -> None:
    ap = sub.add_parser("run", parents=[common], help="book today's session(s) (default command)")
    add_run_args(ap)
    ap.set_defaults(func=cmd_run)


def add_run_args(ap) -> None:
    ap.add_argument("--dry-run", action="store_true", help="go to checkout, read total, STOP before CONFIRM/BOOK")
    ap.add_argument("--capture", action="store_true", help="save full DOM + screenshot at every step")
    ap.add_argument("--date", type=date.fromisoformat, help="target date override (YYYY-MM-DD)")
    ap.add_argument("--program", help="program key override (see config.toml)")
    ap.add_argument("--profile", help="only this profile (see [[profiles]]; 'default' = top-level account)")
    ap.add_argument("--until", help="keep retrying until this club time HH:MM (default: each profile's retry_until)")
    ap.add_argument("--retry-seconds", type=int, help="pause between attempts (default: config)")


def _deadline(until: str, start: datetime) -> datetime:
    t = parse_hhmm(until, "--until")
    d = start.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
    # If the deadline already passed (e.g. a manual daytime test) allow just one attempt.
    return d if d > start else start


def lock_path(cfg, profile_name: str):
    """state/run.lock for the default profile (unchanged), state/run-<name>.lock otherwise."""
    name = "run.lock" if profile_name == "default" else f"run-{profile_name}.lock"
    return cfg.data_dir / "state" / name


def result_line(status: str, mode: str, plan: Plan | None, total=None, attempts=0, detail="",
                screenshot=None) -> str:
    """The RESULT line. Field order is fixed; profile= is always the LAST field."""
    program = plan.key if plan else ""
    target = plan.target if plan else ""
    profile = plan.profile.name if plan else ""
    return (f"RESULT {status} mode={mode} program={program} target={target} total={total} "
            f"attempts={attempts} detail={detail} screenshot={screenshot} profile={profile}")


@dataclass
class _Pending:
    plan: Plan
    deadline: datetime
    pause: int
    n: int = 0
    res: object = None
    tags: list = field(default_factory=list)


def cmd_run(args) -> int:
    cfg = load_config(args.env_file, args.config)
    secrets = [cfg.password, cfg.telegram_token] + [p.cfg.password for p in cfg.profiles]
    setup_logging(cfg.logs, secrets)
    start = now_in(cfg)
    mode = "DRY-RUN" if args.dry_run else "BOOK"
    history = History(cfg.history_file)
    notifier = make_notifier(cfg.telegram_token, cfg.telegram_chat_id)
    state = LocalState(cfg.state_file)
    if cfg.legacy:
        log.info("no config.toml: legacy mode (env vars + bundled example profile)")
    if cfg.env_file_private is False:
        log.warning("%s is readable by other users; run: chmod 600 %s", cfg.env_file, cfg.env_file)
    if cfg.allow_paid_bookings:
        log.warning("PAID BOOKINGS ENABLED: price guard $%.2f", cfg.max_charge)

    def record(status, plan: Plan | None = None, total=None, attempts=0, detail=""):
        history.append(RunRecord(started=start.isoformat(timespec="seconds"),
                                 finished=now_in(cfg).isoformat(timespec="seconds"), mode=mode,
                                 status=status, program=plan.key if plan else "",
                                 target=str(plan.target) if plan else "",
                                 total=total, attempts=attempts, detail=detail,
                                 profile=plan.profile.name if plan else ""))

    # ---- what to book ---------------------------------------------------------------
    if args.date:
        plans = [plan_for_date(cfg, args.date, args.profile, args.program)]
    else:
        plans = plan_profiles(cfg, start.date(), args.profile)
        if args.program:
            plans = [p for p in plans if p.profile.kind == "open_play"][:1]
            plans = [Plan(p.profile, p.profile.cfg.program(args.program).key, p.target,
                          p.profile.cfg.program(args.program)) for p in plans]
    skipped = []
    if not args.date and not args.until:
        # Scheduled-style run: only profiles whose booking window is open now. An explicit
        # --date or --until is a manual run and overrides this (dry-runs at any hour).
        plans, skipped = due_plans(plans, start)
        for pl, why in skipped:
            log.info("skip %s target=%s profile=%s: %s (now %s)", pl.label, pl.target,
                     pl.profile.name, why, start.strftime("%H:%M"))
    if not plans:
        log.info("RESULT NOTHING_TO_DO run_day=%s", start.strftime("%a %Y-%m-%d"))
        detail = (f"not due at {start:%H:%M}: " + "; ".join(f"{p.profile.name} {w}" for p, w in skipped)
                  if skipped else f"no program for run day {start:%a}")
        record("NOTHING_TO_DO", detail=detail)
        write_status_file(cfg)
        return 0

    # ---- per-plan preconditions (a bad profile never blocks the others) ------------------
    exit_code, ready = 0, []
    for plan in plans:
        prof = plan.profile
        msg = ""
        if not prof.enabled and not args.dry_run:
            # A disabled profile may be tested with --dry-run, never booked.
            msg = f"profile {prof.name} is disabled (enabled = false); only --dry-run is allowed"
        elif not prof.has_credentials():
            msg = (f"profile {prof.name}: login email or password missing "
                   f"(env {prof.email_env} / {prof.password_env}, or keychain)")
        elif prof.kind == "open_play" and not prof.cfg.player_name:
            msg = ("account.player_name is not set (config.toml or PBP_PLAYER_NAME)" if prof.is_default
                   else f"profile {prof.name}: player_name is not set")
        if msg:
            # Same field layout as every other RESULT line (parsed by external monitors).
            log.error(result_line("ERROR", mode, plan, detail=msg))
            record("ERROR", plan, detail=msg)
            exit_code = 1
        else:
            ready.append(plan)

    # Only one booking process per profile at a time (a manual run must not race the
    # scheduled one). Locks are taken for every profile before any browser starts.
    locks, runnable = {}, []
    for plan in ready:
        name = plan.profile.name
        if name not in locks:
            lk = RunLock(lock_path(cfg, name))
            locks[name] = lk if lk.acquire() else None
        if locks[name] is None:
            msg = f"another run holds {lock_path(cfg, name)}"
            log.error(result_line("LOCKED", mode, plan, detail=msg))
            record("LOCKED", plan, detail=msg)
            exit_code = 1
        else:
            runnable.append(plan)
    try:
        if runnable and _book_all(cfg, args, runnable, mode, start, state, notifier, record):
            exit_code = 1
    finally:
        for lk in locks.values():
            if lk:
                lk.release()
    write_status_file(cfg)
    return exit_code


def _attempt(plan: Plan, args):
    """One attempt for a plan, dispatched by profile kind (imports Playwright lazily)."""
    from .. import flow
    tag = f"{datetime.now(plan.profile.cfg.tz):%Y%m%d-%H%M%S}-{plan.label.replace('/', '-')}-{plan.target.isoformat()}"
    if plan.profile.kind == "court":
        from ..court import flow as court_flow
        return court_flow.attempt(plan.profile, plan.target, dry_run=args.dry_run,
                                  capture=args.capture, tag=tag)
    return flow.attempt(plan.profile.cfg, plan.program, plan.target, dry_run=args.dry_run,
                        capture=args.capture, tag=tag)


def _book_all(cfg, args, plans, mode, start, state, notifier, record) -> int:
    """Round-robin retry loop over every plan. Caller holds the run locks. Returns 1 on any failure."""
    from ..flow import BOOKED, RETRYABLE, UNVERIFIED

    pending: list[_Pending] = []
    for plan in plans:
        pc = plan.profile.cfg
        log.info("start mode=%s program=%s target=%s capture=%s profile=%s", mode, plan.key,
                 plan.target, args.capture, plan.profile.name)
        if state.is_booked(plan.state_key, plan.target.isoformat()):
            log.info("RESULT ALREADY_BOOKED program=%s target=%s (local state) profile=%s",
                     plan.key, plan.target, plan.profile.name)
            record("ALREADY_BOOKED", plan, detail="local state")
            continue
        pending.append(_Pending(plan, _deadline(args.until or pc.retry_until, start),
                                args.retry_seconds or pc.retry_seconds))

    exit_code = 0
    while pending:
        for item in list(pending):
            item.n += 1
            res = _attempt(item.plan, args)
            item.res = res
            log.info("attempt %d (%s): %s %s total=%s", item.n, item.plan.label, res.status, res.detail, res.total)
            if res.status in RETRYABLE and now_in(cfg) < item.deadline:
                continue  # try again next round
            pending.remove(item)
            if _finish(item, mode, state, notifier, record, BOOKED, UNVERIFIED):
                exit_code = 1
        if pending:
            time.sleep(min(i.pause for i in pending))
    return exit_code


def _finish(item: _Pending, mode, state, notifier, record, BOOKED, UNVERIFIED) -> bool:
    """Record one finished plan. Returns True when it did not succeed."""
    plan, res, n = item.plan, item.res, item.n
    pc = plan.profile.cfg
    if res.status in (BOOKED, UNVERIFIED):  # unverified also recorded so we never re-book that date
        state.mark_booked(plan.state_key, plan.target.isoformat(),
                          f"{datetime.now(pc.tz):%Y-%m-%d %H:%M %Z} total={res.total}")
    log.info(result_line(res.status, mode, plan, res.total, n, res.detail, res.screenshot))
    record(res.status, plan, res.total, n, res.detail)
    icon = "✅" if res.status in OK_EXIT else "⚠️"
    who = "" if plan.profile.is_default else f" [{plan.profile.name}]"
    notifier.send(f"{icon} PlayByPoint {mode}: {res.status}{who}\n{plan.key} {plan.target:%a %b %d}\n"
                  f"total={res.total}\n{res.detail}")
    return res.status not in OK_EXIT
