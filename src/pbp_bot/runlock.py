"""Single-run lock: two overlapping bot processes (e.g. a manual run during the scheduled
one) must never both reach CONFIRM for the same date.

The lock is a file created atomically (O_EXCL) in state/. A lock older than STALE_AFTER
(crashed run) is taken over. Works the same on Windows, macOS and Linux.
"""
from __future__ import annotations

import os
import time
from pathlib import Path

STALE_AFTER = 2 * 3600  # seconds; a booking run never takes this long


class RunLock:
    def __init__(self, path: Path):
        self.path = path
        self.held = False

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                try:
                    if time.time() - self.path.stat().st_mtime > STALE_AFTER:
                        self.path.unlink()  # stale lock from a crashed run
                        continue
                except FileNotFoundError:
                    continue
                return False
            with os.fdopen(fd, "w") as f:
                f.write(f"pid={os.getpid()} since={time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            self.held = True
            return True
        return False

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.release()
