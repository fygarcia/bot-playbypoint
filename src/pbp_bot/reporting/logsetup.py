"""Logging: console + rotating file logs/pbp-bot.log, with secret redaction.

The `RESULT <STATUS> ...` line format is unchanged so existing log greps keep working.
"""
from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_NAME = "pbp-bot.log"
MAX_BYTES = 1_000_000   # rotate at ~1 MB
BACKUPS = 5             # keep pbp-bot.log.1 .. .5


class RedactFilter(logging.Filter):
    """Replaces any known secret value with *** before a record is written anywhere."""

    def __init__(self, secrets: list[str]):
        super().__init__()
        self.secrets = [s for s in secrets if s]  # every non-empty secret, however short

    def filter(self, record: logging.LogRecord) -> bool:
        if self.secrets:
            msg = record.getMessage()
            for s in self.secrets:
                msg = msg.replace(s, "***")
            record.msg, record.args = msg, None
            if record.exc_info:  # format the traceback now so it can be redacted too
                text = logging.Formatter().formatException(record.exc_info)
                for s in self.secrets:
                    text = text.replace(s, "***")
                record.exc_text, record.exc_info = text, None
        return True


def setup_logging(logs_dir: Path, secrets: list[str] = (), console: bool = True) -> logging.Logger:
    logs_dir.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("pbp")
    log.setLevel(logging.INFO)
    for h in list(log.handlers):  # idempotent when main() runs more than once (tests)
        log.removeHandler(h)
        h.close()
    for f in list(log.filters):
        log.removeFilter(f)
    log.addFilter(RedactFilter(list(secrets)))
    handlers: list[logging.Handler] = [
        RotatingFileHandler(logs_dir / LOG_NAME, maxBytes=MAX_BYTES, backupCount=BACKUPS,
                            encoding="utf-8")]
    if console:
        handlers.append(logging.StreamHandler(sys.stdout))
    for h in handlers:
        h.setFormatter(fmt)
        log.addHandler(h)
    log.propagate = False
    return log
