"""Credential commands. The HUMAN types secrets; an AI agent must never see them.

  pbp-bot set-password        prompt (hidden) -> OS keychain, or --store env -> .env (chmod 600)
  pbp-bot set-password --telegram   same for the optional Telegram bot token
  pbp-bot forget-password     remove it from the keychain and .env
  pbp-bot check-credentials   sign in once, headless; prints only OK / failed + the source
"""
from __future__ import annotations

import getpass
import sys

from .. import credentials
from ..config import load_config

AGENT_HINT = ("This command needs a human at a real terminal. If you are an AI agent, STOP and ask "
              "the user to run it themselves:\n    uv run pbp-bot set-password")


def add_parser(sub, common) -> None:
    ap = sub.add_parser("set-password", parents=[common], help="store the site password (typed by you, hidden)")
    ap.add_argument("--store", choices=["keychain", "env"], default="keychain",
                    help="keychain (default) or env (.env file fallback, chmod 600)")
    ap.add_argument("--telegram", action="store_true", help="store the Telegram bot token instead")
    ap.set_defaults(func=cmd_set_password)

    fp = sub.add_parser("forget-password", parents=[common], help="delete the stored password from keychain and .env")
    fp.set_defaults(func=cmd_forget)

    cc = sub.add_parser("check-credentials", parents=[common], help="test the sign-in (prints no secrets)")
    cc.set_defaults(func=cmd_check)


def _prompt_twice(label: str) -> str:
    first = getpass.getpass(f"{label} (typing is hidden): ")
    if not first:
        raise SystemExit("nothing entered - unchanged")
    if getpass.getpass(f"Repeat {label.lower()}: ") != first:
        raise SystemExit("entries did not match - unchanged")
    return first


def cmd_set_password(args) -> int:
    if not sys.stdin.isatty():
        print(AGENT_HINT, file=sys.stderr)
        return 2
    cfg = load_config(args.env_file, args.config, need_secrets=False)
    if args.telegram:
        user, env_name, label = credentials.TELEGRAM_USER, "TELEGRAM_BOT_TOKEN", "Telegram bot token"
    else:
        if not cfg.email:
            raise SystemExit("set account.email in config.toml first (uv run pbp-bot init)")
        user, env_name, label = cfg.email, "PBP_PASSWORD", f"PlayByPoint password for {cfg.email}"
    secret = _prompt_twice(label)

    if args.store == "keychain":
        try:
            credentials.keyring_set(user, secret)
            print(f"Saved in the OS keychain ({credentials.keyring_backend_name()}), "
                  f"service '{credentials.SERVICE}'.")
            return 0
        except RuntimeError as e:
            print(f"Keychain not available ({e}).")
            if input("Save to the .env file instead (owner-only file, gitignored)? [y/N] ").lower() != "y":
                return 1
    credentials.write_env_secret(cfg.env_file, env_name, secret)
    print(f"Saved to {cfg.env_file.resolve()} (permissions restricted to you).")
    return 0


def cmd_forget(args) -> int:
    cfg = load_config(args.env_file, args.config, need_secrets=False)
    k = credentials.keyring_delete(cfg.email) if cfg.email else False
    e = credentials.remove_env_secret(cfg.env_file, "PBP_PASSWORD")
    print(f"keychain: {'removed' if k else 'nothing to remove'}; .env: {'removed' if e else 'nothing to remove'}")
    return 0


def cmd_check(args) -> int:
    cfg = load_config(args.env_file, args.config, need_secrets=False)
    if not cfg.email:
        print("FAIL: no account email configured (uv run pbp-bot init)")
        return 1
    if cfg.password_source == "missing":
        print("FAIL: no password stored. A human must run:  uv run pbp-bot set-password")
        return 1
    from ..flow import check_login  # needs Playwright browsers installed
    ok, why = check_login(cfg)
    print(f"{'OK' if ok else 'FAIL'}: {why} (account {cfg.email}, password from {cfg.password_source})")
    return 0 if ok else 1
