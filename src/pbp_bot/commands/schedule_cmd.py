"""`pbp-bot schedule install|remove|show`: manage the OS scheduler entry."""
from __future__ import annotations

import sys

from ..config import load_config
from ..scheduler import backend, build_spec
from ..scheduler.base import local_triggers, tz_drift_warning

DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def add_parser(sub, common) -> None:
    ap = sub.add_parser("schedule", parents=[common], help="install / remove / show the OS scheduler entry")
    ap.add_argument("action", choices=["install", "remove", "show"])
    ap.add_argument("--windows-logged-off", action="store_true",
                    help="Windows: run even when nobody is logged on (asks for the Windows password)")
    ap.set_defaults(func=cmd_schedule)


def cmd_schedule(args) -> int:
    cfg = load_config(args.env_file, args.config, need_secrets=False)
    spec = build_spec(cfg)
    mod = backend()
    win_opts = {"logged_off": args.windows_logged_off} if sys.platform.startswith("win") else {}

    if args.action == "show":
        for hh, mm, days in spec.run_slots():  # one line per booking time
            print(f"Club time: {hh:02d}:{mm:02d} {cfg.timezone} on "
                  f"{', '.join(DAY[d] for d in days) or '(no enabled programs)'}")
        for (hh, mm), days in sorted(local_triggers(spec).items()):
            print(f"This computer: {hh:02d}:{mm:02d} local on {', '.join(DAY[d] for d in sorted(days))}")
        print(f"Command: {' '.join(spec.command)}\n")
        print(mod.render(spec, **win_opts))
        st = mod.query(spec)
        print(f"Installed: {'yes' if st.installed else 'no'} - {st.detail}")
    elif args.action == "install":
        if not spec.club_weekdays:
            raise SystemExit("no enabled programs - nothing to schedule")
        print(mod.install(spec, **win_opts))
    else:
        print(mod.remove(spec))
    warn = tz_drift_warning(spec)
    if warn and args.action != "remove":
        print(f"WARNING: {warn}")
    return 0
