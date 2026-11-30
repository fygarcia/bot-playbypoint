"""Command line entry point.

    uv run pbp-bot [run] [--dry-run] [--capture] [--date YYYY-MM-DD] [--program KEY]
    uv run pbp-bot init | set-password | forget-password | check-credentials
    uv run pbp-bot status
    uv run pbp-bot schedule install|remove|show

`run` is the default, so the original `uv run pbp-bot --dry-run` style still works.
"""
from __future__ import annotations

import argparse
import sys

from .commands import init_cmd, run, schedule_cmd, secrets_cmd, status_cmd

COMMANDS = {"run", "init", "set-password", "forget-password", "check-credentials", "status", "schedule"}


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pbp-bot", description="PlayByPoint auto-booker")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", help="path to config.toml (default PBP_CONFIG or ./config.toml)")
    common.add_argument("--env-file", help="path to .env (default PBP_ENV_FILE or .env next to config)")
    sub = ap.add_subparsers(dest="command", required=True)
    # Every sub-command gets the shared --config/--env-file options via `common`.
    for mod in (run, init_cmd, secrets_cmd, status_cmd, schedule_cmd):
        mod.add_parser(sub, common)
    return ap


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # never crash on emoji in a cp1252 console
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in COMMANDS and argv[0] not in ("-h", "--help"):
        argv.insert(0, "run")  # backward compatible: bare flags mean `run`
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
