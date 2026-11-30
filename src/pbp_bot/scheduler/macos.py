"""macOS launchd backend: a LaunchAgent plist in ~/Library/LaunchAgents.

LaunchAgents run inside the user's login session, so the bot can read the password
from the login Keychain. The Mac must be awake at the booking time; a missed run
fires once when it wakes, which is usually too late. Schedule a wake a few minutes
before, e.g.:  sudo pmset repeat wakeorpoweron MTWRFSU 23:55:00
"""
from __future__ import annotations

import os
import plistlib
from pathlib import Path

from .base import SchedState, ScheduleSpec, local_triggers, run

NAME = "macos-launchd"


def label(spec: ScheduleSpec) -> str:
    return f"com.{spec.name}"


def plist_path(spec: ScheduleSpec) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{label(spec)}.plist"


def render(spec: ScheduleSpec) -> str:
    intervals = [{"Weekday": (d + 1) % 7, "Hour": hh, "Minute": mm}  # launchd: 0 = Sunday
                 for (hh, mm), days in sorted(local_triggers(spec).items()) for d in sorted(days)]
    doc = {
        "Label": label(spec),
        "ProgramArguments": spec.command,
        "WorkingDirectory": str(spec.workdir),
        "StartCalendarInterval": intervals,
        "StandardOutPath": str(spec.log_path),
        "StandardErrorPath": str(spec.log_path),
        "RunAtLoad": False,
    }
    return plistlib.dumps(doc).decode()


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install(spec: ScheduleSpec) -> str:
    p = plist_path(spec)
    p.parent.mkdir(parents=True, exist_ok=True)
    spec.log_path.parent.mkdir(parents=True, exist_ok=True)
    run(["launchctl", "bootout", f"{_domain()}/{label(spec)}"])  # replace an older copy
    p.write_text(render(spec), encoding="utf-8")
    r = run(["launchctl", "bootstrap", _domain(), str(p)])
    if r.returncode != 0:
        raise RuntimeError(f"launchctl bootstrap failed: {(r.stderr or r.stdout).strip()}")
    return (f"Installed LaunchAgent {label(spec)} ({p}). The Mac must be awake at the booking "
            "time: consider `sudo pmset repeat wakeorpoweron MTWRFSU 23:55:00`.")


def remove(spec: ScheduleSpec) -> str:
    run(["launchctl", "bootout", f"{_domain()}/{label(spec)}"])
    p = plist_path(spec)
    if p.exists():
        p.unlink()
        return f"Removed LaunchAgent {label(spec)}."
    return f"no LaunchAgent {label(spec)} to remove"


def query(spec: ScheduleSpec) -> SchedState:
    r = run(["launchctl", "print", f"{_domain()}/{label(spec)}"])
    if r.returncode == 0:
        return SchedState(NAME, True, f"LaunchAgent {label(spec)} loaded")
    if plist_path(spec).exists():
        return SchedState(NAME, False, f"plist exists but is not loaded: {plist_path(spec)}")
    return SchedState(NAME, False, "not installed")
