"""Command line entry point: `uv run pbp-bot [--dry-run] [--capture] [--date YYYY-MM-DD] [--program morning|weekend]`."""
from __future__ import annotations

import argparse
import logging
import sys
import time
from datetime import date, datetime, timedelta

from .config import load_config
from .flow import ALREADY, BOOKED, DRY_RUN_OK, RETRYABLE, UNVERIFIED, attempt, run_tag
from .idempotency import LocalState
from .notifier import make_notifier
from .schedule import ET, PROGRAMS, now_et, plan_for, program_for_target

log = logging.getLogger("pbp")


def _setup_logging(cfg) -> None:
    cfg.logs.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger("pbp")
    root.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(cfg.logs / "pbp-bot.log", encoding="utf-8")):
        h.setFormatter(fmt)
        root.addHandler(h)


def parse_args(argv=None):
    ap = argparse.ArgumentParser(prog="pbp-bot", description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="go to checkout, read total, STOP before CONFIRM")
    ap.add_argument("--capture", action="store_true", help="save full DOM + screenshot at every step")
    ap.add_argument("--date", type=date.fromisoformat, help="target date override (YYYY-MM-DD)")
    ap.add_argument("--program", choices=sorted(PROGRAMS), help="program override")
    ap.add_argument("--until", default="00:10", help="keep retrying until this ET time HH:MM (default 00:10)")
    ap.add_argument("--retry-seconds", type=int, default=20, help="pause between attempts")
    ap.add_argument("--env-file", help="path to .env (default PBP_ENV_FILE or ./.env)")
    return ap.parse_args(argv)


def _deadline(until: str, start: datetime) -> datetime:
    hh, mm = map(int, until.split(":"))
    d = start.replace(hour=hh, minute=mm, second=0, microsecond=0)
    # If the deadline already passed (e.g. a manual daytime test) allow just one attempt.
    return d if d > start else start


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config(args.env_file)
    _setup_logging(cfg)
    start = now_et()

    if args.date:
        target = args.date
        program = PROGRAMS[args.program] if args.program else program_for_target(target)
    else:
        plan = plan_for(start.date())
        if plan is None:
            log.info("RESULT NOTHING_TO_DO run_day=%s", start.strftime("%a %Y-%m-%d"))
            return 0
        program, target = plan
        if args.program:
            program = PROGRAMS[args.program]

    mode = "DRY-RUN" if args.dry_run else "BOOK"
    notifier = make_notifier(cfg.telegram_token, cfg.telegram_chat_id)
    state = LocalState(cfg.state_file)
    log.info("start mode=%s program=%s target=%s capture=%s", mode, program.key, target, args.capture)

    if state.is_booked(program.key, target.isoformat()):
        log.info("RESULT %s program=%s target=%s (local state)", ALREADY, program.key, target)
        return 0

    deadline = _deadline(args.until, start)
    n = 0
    while True:
        n += 1
        res = attempt(cfg, program, target, dry_run=args.dry_run, capture=args.capture,
                      tag=run_tag(program, target))
        log.info("attempt %d: %s %s total=%s", n, res.status, res.detail, res.total)
        if res.status not in RETRYABLE or now_et() >= deadline:
            break
        time.sleep(args.retry_seconds)

    if res.status in (BOOKED, UNVERIFIED):  # unverified also recorded so we never re-book that date
        state.mark_booked(program.key, target.isoformat(), f"{now_et():%Y-%m-%d %H:%M} ET total={res.total}")
    line = (f"RESULT {res.status} mode={mode} program={program.key} target={target} "
            f"total={res.total} attempts={n} detail={res.detail} screenshot={res.screenshot}")
    log.info(line)
    icon = "✅" if res.status in (BOOKED, DRY_RUN_OK, ALREADY) else "⚠️"
    notifier.send(f"{icon} PlayByPoint {mode}: {res.status}\n{program.key} {target:%a %b %d}\n"
                  f"total={res.total}\n{res.detail}")
    return 0 if res.status in (BOOKED, DRY_RUN_OK, ALREADY) else 1


if __name__ == "__main__":
    raise SystemExit(main())
