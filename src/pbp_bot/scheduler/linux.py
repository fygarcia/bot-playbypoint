"""Linux backend: a systemd *user* timer when available, otherwise a crontab block.

systemd timers take the club timezone directly in OnCalendar (no DST drift). For a
user timer to fire while you are logged out run once:  loginctl enable-linger $USER
The machine must be powered on (and not suspended) at the booking time.
`query` also recognises a system-wide timer of the same name (server installs).
"""
from __future__ import annotations

import shlex
from pathlib import Path

from .base import SchedState, ScheduleSpec, local_triggers, run

DAY = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
BEGIN, END = "# BEGIN bot-playbypoint {name}", "# END bot-playbypoint {name}"


def has_systemd_user() -> bool:
    return run(["systemctl", "--user", "show-environment"], timeout=10).returncode == 0


def unit_dir() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def _exec_line(argv: list[str]) -> str:
    return " ".join(f'"{a}"' if (" " in a or not a) else a for a in argv)


def on_calendar_lines(spec: ScheduleSpec) -> list[str]:
    """One OnCalendar= line per booking time (club zone, so no DST drift)."""
    return [f"OnCalendar={','.join(DAY[d] for d in sorted(days))} *-*-* {h:02d}:{m:02d}:00 {spec.club_tz}"
            for h, m, days in spec.run_slots() if days]


def render_units(spec: ScheduleSpec) -> tuple[str, str]:
    calendars = "\n".join(on_calendar_lines(spec))
    service = f"""[Unit]
Description=bot-playbypoint booking run

[Service]
Type=oneshot
WorkingDirectory={spec.workdir}
ExecStart={_exec_line(spec.command)}
"""
    timer = f"""[Unit]
Description=bot-playbypoint schedule ({spec.times_label()} {spec.club_tz})

[Timer]
{calendars}
AccuracySec=1s
Persistent=false

[Install]
WantedBy=timers.target
"""
    return service, timer


def render_cron(spec: ScheduleSpec) -> str:
    lines = [BEGIN.format(name=spec.name),
             f"# times are this computer's local time for {spec.times_label()} {spec.club_tz}"]
    cmd = " ".join(shlex.quote(a) for a in spec.command)
    for (hh, mm), days in sorted(local_triggers(spec).items()):
        dow = ",".join(str(n) for n in sorted((d + 1) % 7 for d in days))  # cron: 0 = Sunday
        lines.append(f"{mm} {hh} * * {dow} cd {shlex.quote(str(spec.workdir))} && {cmd} "
                     f">> {shlex.quote(str(spec.log_path))} 2>&1")
    lines.append(END.format(name=spec.name))
    return "\n".join(lines) + "\n"


def render(spec: ScheduleSpec) -> str:
    if has_systemd_user():
        service, timer = render_units(spec)
        return f"# {unit_dir()}/{spec.name}.service\n{service}\n# {unit_dir()}/{spec.name}.timer\n{timer}"
    return render_cron(spec)


def _strip_block(text: str, name: str) -> str:
    out, skip = [], False
    for line in text.splitlines():
        if line.strip() == BEGIN.format(name=name):
            skip = True
        elif line.strip() == END.format(name=name):
            skip = False
            continue
        if not skip:
            out.append(line)
    return "\n".join(out) + ("\n" if out else "")


def _crontab() -> str:
    r = run(["crontab", "-l"])
    return r.stdout if r.returncode == 0 else ""


def _write_crontab(text: str) -> None:
    r = run(["crontab", "-"], input=text)
    if r.returncode != 0:
        raise RuntimeError(f"crontab update failed: {r.stderr.strip()}")


def install(spec: ScheduleSpec) -> str:
    spec.log_path.parent.mkdir(parents=True, exist_ok=True)
    if has_systemd_user():
        service, timer = render_units(spec)
        d = unit_dir()
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{spec.name}.service").write_text(service)
        (d / f"{spec.name}.timer").write_text(timer)
        run(["systemctl", "--user", "daemon-reload"])
        r = run(["systemctl", "--user", "enable", "--now", f"{spec.name}.timer"])
        if r.returncode != 0:
            raise RuntimeError(f"systemctl enable failed: {r.stderr.strip()}")
        return (f"Installed systemd user timer {spec.name}.timer. To run while logged out: "
                "loginctl enable-linger $USER")
    _write_crontab(_strip_block(_crontab(), spec.name) + render_cron(spec))
    return f"Installed crontab entry '{spec.name}' (local time)."


def remove(spec: ScheduleSpec) -> str:
    msgs = []
    d = unit_dir()
    if (d / f"{spec.name}.timer").exists():
        run(["systemctl", "--user", "disable", "--now", f"{spec.name}.timer"])
        for ext in ("timer", "service"):
            (d / f"{spec.name}.{ext}").unlink(missing_ok=True)
        run(["systemctl", "--user", "daemon-reload"])
        msgs.append(f"removed systemd user timer {spec.name}.timer")
    tab = _crontab()
    if BEGIN.format(name=spec.name) in tab:
        _write_crontab(_strip_block(tab, spec.name))
        msgs.append("removed crontab entry")
    return "; ".join(msgs) or "nothing to remove"


def _next_elapse(user: bool, unit: str) -> str | None:
    args = ["systemctl"] + (["--user"] if user else []) + ["list-timers", "--all", "--no-legend", unit]
    r = run(args, timeout=10)
    line = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
    parts = line.split()
    # "<Day> <date> <time> <TZ> <left...>" -> keep the first four tokens
    return " ".join(parts[:4]) if len(parts) >= 4 and parts[0] != "-" else None


def query(spec: ScheduleSpec) -> SchedState:
    unit = f"{spec.name}.timer"
    for user, where in ((True, "systemd user"), (False, "systemd system")):
        args = ["systemctl"] + (["--user"] if user else []) + ["is-enabled", unit]
        r = run(args, timeout=10)
        if r.returncode == 0 and r.stdout.strip() in ("enabled", "static", "linked"):
            active = run(["systemctl"] + (["--user"] if user else []) + ["is-active", unit], timeout=10)
            return SchedState("linux-" + where.replace(" ", "-"), True,
                              f"{where} timer {unit} {active.stdout.strip() or '?'}",
                              _next_elapse(user, unit))
    if BEGIN.format(name=spec.name) in _crontab():
        return SchedState("linux-cron", True, f"crontab entry '{spec.name}'")
    return SchedState("linux", False, "not installed")
