"""OS scheduler integration: Windows Task Scheduler, macOS launchd, Linux systemd/cron.

Every backend implements the same four functions on a ScheduleSpec:
    render(spec) -> str          the native artifact (task XML / plist / units / cron block)
    install(spec) -> str         create or replace the entry, return a human message
    remove(spec) -> str          delete the entry
    query(spec) -> SchedState    is it installed? next run? (used by `pbp-bot status`)
"""
from __future__ import annotations

import sys

from .base import SchedState, ScheduleSpec, build_spec  # noqa: F401


def backend(platform: str | None = None):
    """Return the backend module for this OS."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        from . import windows as mod
    elif platform == "darwin":
        from . import macos as mod
    else:
        from . import linux as mod
    return mod
