"""`pbp-bot status`: print the at-a-glance report and refresh STATUS.md."""
from __future__ import annotations

import logging

from ..config import load_config
from ..reporting.history import History
from ..reporting.status import render_status
from ..schedule import now_in
from ..scheduler import backend, build_spec
from ..scheduler.base import tz_drift_warning

log = logging.getLogger("pbp")


def add_parser(sub, common) -> None:
    ap = sub.add_parser("status", parents=[common], help="show what is enabled, schedules, last runs and errors")
    ap.add_argument("--no-scheduler-check", action="store_true", help="skip querying the OS scheduler")
    ap.set_defaults(func=cmd_status)


def build_report(cfg, check_scheduler: bool = True) -> str:
    sched, warn = None, None
    if check_scheduler:
        try:
            spec = build_spec(cfg)
            sched = backend().query(spec)
            warn = tz_drift_warning(spec)
        except Exception as e:  # status must always render
            log.debug("scheduler query failed: %s", e)
    return render_status(cfg, History(cfg.history_file).load(), sched, now_in(cfg), warn)


def write_status_file(cfg, check_scheduler: bool = True) -> str:
    text = build_report(cfg, check_scheduler)
    try:
        cfg.status_file.parent.mkdir(parents=True, exist_ok=True)
        cfg.status_file.write_text(text, encoding="utf-8")
    except OSError as e:
        log.warning("could not write %s: %s", cfg.status_file, e)
    return text


def cmd_status(args) -> int:
    cfg = load_config(args.env_file, args.config, need_secrets=False)
    text = write_status_file(cfg, not args.no_scheduler_check)
    print(text)
    print(f"(saved to {cfg.status_file.resolve()})")
    return 0
