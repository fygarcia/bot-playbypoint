"""`pbp-bot run` (the default): book today's planned session(s), with retries.

Flow per planned (program, target): local-state check -> attempt() until it is not
retryable or the retry deadline passes -> record state/history -> notify. After all
plans, STATUS.md is regenerated so the at-a-glance report is always fresh.
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime

from ..config import load_config, parse_hhmm
from ..idempotency import LocalState
from ..notifier import make_notifier
from ..runlock import RunLock
from ..reporting.history import History, RunRecord
from ..reporting.logsetup import setup_logging
from ..schedule import now_in, plan_all, program_for_target
from .status_cmd import write_status_file

log = logging.getLogger("pbp")
OK_EXIT = {"BOOKED", "DRY_RUN_OK", "ALREADY_BOOKED"}


def add_parser(sub, common) -> None:
    ap = sub.add_parser("run", parents=[common], help="book today's session(s) (default command)")
    add_run_args(ap)
    ap.set_defaults(func=cmd_run)


def add_run_args(ap) -> None:
    ap.add_argument("--dry-run", action="store_true", help="go to checkout, read total, STOP before CONFIRM")
    ap.add_argument("--capture", action="store_true", help="save full DOM + screenshot at every step")
    ap.add_argument("--date", type=date.fromisoformat, help="target date override (YYYY-MM-DD)")
    ap.add_argument("--program", help="program key override (see config.toml)")
    ap.add_argument("--until", help="keep retrying until this club time HH:MM (default: config retry_until)")
    ap.add_argument("--retry-seconds", type=int, help="pause between attempts (default: config)")


def _deadline(until: str, start: datetime) -> datetime:
    t = parse_hhmm(until, "--until")
    d = start.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
    # If the deadline already passed (e.g. a manual daytime test) allow just one attempt.
    return d if d > start else start


def cmd_run(args) -> int:
    cfg = load_config(args.env_file, args.config)
    setup_logging(cfg.logs, [cfg.password, cfg.telegram_token])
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

    def record(status, program="", target="", total=None, attempts=0, detail=""):
        history.append(RunRecord(started=start.isoformat(timespec="seconds"),
                                 finished=now_in(cfg).isoformat(timespec="seconds"), mode=mode,
                                 status=status, program=program, target=str(target or ""),
                                 total=total, attempts=attempts, detail=detail))

    # ---- what to book ---------------------------------------------------------------
    if args.date:
        program = cfg.program(args.program) if args.program else program_for_target(cfg, args.date)
        plans = [(program, args.date)]
    else:
        plans = plan_all(cfg, start.date())
        if args.program:
            plans = [(cfg.program(args.program), t) for _, t in plans[:1]]
    if not plans:
        log.info("RESULT NOTHING_TO_DO run_day=%s", start.strftime("%a %Y-%m-%d"))
        record("NOTHING_TO_DO", detail=f"no program for run day {start:%a}")
        write_status_file(cfg)
        return 0
    if not cfg.player_name:
        msg = "account.player_name is not set (config.toml or PBP_PLAYER_NAME)"
        # Same field layout as every other RESULT line (parsed by external monitors).
        log.error("RESULT ERROR mode=%s program=%s target=%s total=None attempts=0 detail=%s",
                  mode, plans[0][0].key, plans[0][1], msg)
        record("ERROR", detail=msg)
        write_status_file(cfg)
        return 1

    # Only one booking process at a time (a manual run must not race the scheduled one).
    lock = RunLock(cfg.data_dir / "state" / "run.lock")
    if not lock.acquire():
        program, target = plans[0]
        msg = f"another run holds {lock.path}"
        log.error("RESULT LOCKED mode=%s program=%s target=%s total=None attempts=0 detail=%s",
                  mode, program.key, target, msg)
        record("LOCKED", program.key, target, detail=msg)
        write_status_file(cfg)
        return 1
    with lock:
        return _book_all(cfg, args, plans, mode, start, state, notifier, record)


def _book_all(cfg, args, plans, mode, start, state, notifier, record) -> int:
    """Run the retry loop for every planned (program, target). Caller holds the run lock."""
    from ..flow import BOOKED, RETRYABLE, UNVERIFIED, attempt, run_tag

    deadline = _deadline(args.until or cfg.retry_until, start)
    pause = args.retry_seconds or cfg.retry_seconds
    exit_code = 0
    for program, target in plans:
        log.info("start mode=%s program=%s target=%s capture=%s", mode, program.key, target, args.capture)
        if state.is_booked(program.key, target.isoformat()):
            log.info("RESULT ALREADY_BOOKED program=%s target=%s (local state)", program.key, target)
            record("ALREADY_BOOKED", program.key, target, detail="local state")
            continue
        n = 0
        while True:
            n += 1
            res = attempt(cfg, program, target, dry_run=args.dry_run, capture=args.capture,
                          tag=run_tag(cfg, program, target))
            log.info("attempt %d: %s %s total=%s", n, res.status, res.detail, res.total)
            if res.status not in RETRYABLE or now_in(cfg) >= deadline:
                break
            time.sleep(pause)

        if res.status in (BOOKED, UNVERIFIED):  # unverified also recorded so we never re-book that date
            state.mark_booked(program.key, target.isoformat(),
                              f"{now_in(cfg):%Y-%m-%d %H:%M %Z} total={res.total}")
        log.info(f"RESULT {res.status} mode={mode} program={program.key} target={target} "
                 f"total={res.total} attempts={n} detail={res.detail} screenshot={res.screenshot}")
        record(res.status, program.key, target, res.total, n, res.detail)
        icon = "✅" if res.status in OK_EXIT else "⚠️"
        notifier.send(f"{icon} PlayByPoint {mode}: {res.status}\n{program.key} {target:%a %b %d}\n"
                      f"total={res.total}\n{res.detail}")
        if res.status not in OK_EXIT:
            exit_code = 1
    write_status_file(cfg)
    return exit_code
