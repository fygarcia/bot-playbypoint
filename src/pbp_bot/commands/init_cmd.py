"""`pbp-bot init`: create config.toml (no secrets in it).

Interactive by default (asks each question with a default). Every answer can also be
given as a flag, so an AI agent can run it non-interactively with --non-interactive;
the password is NOT part of init - the human stores it with `set-password`.

  uv run pbp-bot init --non-interactive --email you@example.com --player "Jane Doe" \
      --from-example patch-reef-open-play
  uv run pbp-bot init --non-interactive --email you@example.com --player "Jane Doe" \
      --timezone America/Chicago --program "morning=https://app.playbypoint.com/programs/<slug>@Mon-Fri"
"""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from ..config import EXAMPLES_DIR, WEEKDAYS, parse_weekdays, read_toml, ConfigError

DAY = [d.capitalize() for d in WEEKDAYS]


def add_parser(sub, common) -> None:
    ap = sub.add_parser("init", parents=[common], help="create config.toml (wizard or flags)")
    ap.add_argument("--output", default="config.toml", help="file to write (default ./config.toml)")
    ap.add_argument("--force", action="store_true", help="overwrite an existing config file")
    ap.add_argument("--non-interactive", action="store_true", help="never prompt; use flags/defaults")
    ap.add_argument("--from-example", help="start from examples/<name>.toml (club + programs)")
    ap.add_argument("--email", help="PlayByPoint login email")
    ap.add_argument("--player", help="player name exactly as listed in the booking pop-up")
    ap.add_argument("--timezone", help="club IANA timezone, e.g. America/New_York")
    ap.add_argument("--site-url", help="default https://app.playbypoint.com")
    ap.add_argument("--booking-time", help="club time HH:MM when bookings open (default 00:01)")
    ap.add_argument("--days-ahead", type=int, help="book sessions this many days after the run day")
    ap.add_argument("--retry-until", help="keep retrying until HH:MM club time (default 00:10)")
    ap.add_argument("--program", action="append", default=[],
                    help='KEY=URL@WEEKDAYS, e.g. "morning=https://.../programs/x@Mon-Fri" (repeatable)')
    ap.add_argument("--telegram-chat-id", help="optional Telegram chat id for notifications")
    ap.set_defaults(func=cmd_init)


# --------------------------------------------------------------------------- TOML writer
def _s(v) -> str:
    """TOML basic string (JSON escaping is valid TOML for these values)."""
    return json.dumps(str(v), ensure_ascii=False)


def render_config(v: dict) -> str:
    progs = []
    for p in v["programs"]:
        days = ", ".join(_s(d) for d in p["target_weekdays"])
        progs.append(f"""[[programs]]
key = {_s(p['key'])}
name = {_s(p.get('name', p['key']))}
url = {_s(p['url'])}
target_weekdays = [{days}]       # weekdays of the SESSIONS to book
enabled = {str(p.get('enabled', True)).lower()}
""")
    return f"""# bot-playbypoint configuration. NO SECRETS HERE - the password lives in the OS
# keychain (uv run pbp-bot set-password). See config.example.toml for every option.

[account]
email = {_s(v['email'])}
player_name = {_s(v['player_name'])}       # exactly as shown in the booking pop-up

[club]
site_url = {_s(v['site_url'])}
timezone = {_s(v['timezone'])}             # the club's timezone
book_button_text = {_s(v['book_button_text'])}

[booking]
booking_time = {_s(v['booking_time'])}      # club time the scheduler starts the bot
days_ahead = {int(v['days_ahead'])}
retry_until = {_s(v['retry_until'])}
retry_seconds = {int(v['retry_seconds'])}

{chr(10).join(progs)}
[safety]
max_charge = "0.00"              # only $0.00 bookings are ever confirmed
allow_paid_bookings = false      # see config.example.toml before changing anything here

[notify]
telegram_chat_id = {_s(v.get('telegram_chat_id', ''))}
"""


# --------------------------------------------------------------------------- helpers
def _ask(prompt: str, default: str, interactive: bool) -> str:
    if not interactive:
        return default
    ans = input(f"{prompt} [{default}]: ").strip() if default else input(f"{prompt}: ").strip()
    return ans or default


def _slug_key(url: str) -> str:
    slug = url.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"[^a-z0-9]+", "-", slug.lower()).strip("-")[:24] or "program"


def _parse_program_flag(text: str) -> dict:
    m = re.match(r"^\s*([A-Za-z0-9_-]+)\s*=\s*(https://[^@\s]+)@(.+)$", text)
    if not m:
        raise ConfigError(f'--program must look like KEY=URL@Mon-Fri, got {text!r}')
    days = parse_weekdays(m.group(3))
    return {"key": m.group(1), "name": m.group(1), "url": m.group(2),
            "target_weekdays": [DAY[d] for d in sorted(days)]}


def _ask_programs(interactive: bool) -> list[dict]:
    progs = []
    if not interactive:
        return progs
    print("\nAdd the PlayByPoint program page(s) to book (blank URL to finish).")
    while True:
        url = input("  Program URL (https://app.playbypoint.com/programs/...): ").strip()
        if not url:
            break
        key = _ask("  Short key", _slug_key(url), True)
        name = _ask("  Display name", key, True)
        days = _ask("  Weekdays of the sessions to book (e.g. Mon-Fri or Sat,Sun)", "Mon-Fri", True)
        progs.append({"key": key, "name": name, "url": url,
                      "target_weekdays": [DAY[d] for d in sorted(parse_weekdays(days))]})
    return progs


def cmd_init(args) -> int:
    out = Path(args.output)
    if out.exists() and not args.force:
        raise SystemExit(f"{out} already exists (use --force to overwrite)")
    interactive = not args.non_interactive

    base: dict = {}
    if args.from_example:
        ex = EXAMPLES_DIR / f"{args.from_example.removesuffix('.toml')}.toml"
        if not ex.is_file():
            names = ", ".join(p.stem for p in EXAMPLES_DIR.glob("*.toml"))
            raise SystemExit(f"no example {ex.name}; available: {names}")
        base = read_toml(ex)
    club, bk = base.get("club", {}), base.get("booking", {})

    v = {
        "email": args.email or _ask("PlayByPoint login email", "", interactive),
        "player_name": args.player or _ask("Player name to select (as shown in the booking pop-up)", "", interactive),
        "site_url": args.site_url or club.get("site_url", "https://app.playbypoint.com"),
        "timezone": args.timezone or _ask("Club timezone", club.get("timezone", "America/New_York"), interactive),
        "book_button_text": club.get("book_button_text", "BOOK THIS OPEN PLAY"),
        "booking_time": args.booking_time or _ask("Club time when bookings open (HH:MM)",
                                                  bk.get("booking_time", "00:01"), interactive),
        "days_ahead": args.days_ahead if args.days_ahead is not None else int(
            _ask("Book how many days ahead", str(bk.get("days_ahead", 2)), interactive)),
        "retry_until": args.retry_until or bk.get("retry_until", "00:10"),
        "retry_seconds": bk.get("retry_seconds", 20),
        "telegram_chat_id": args.telegram_chat_id or "",
    }
    progs = [_parse_program_flag(p) for p in args.program]
    if not progs and base.get("programs"):
        progs = [{**p, "target_weekdays": [DAY[d] for d in sorted(parse_weekdays(p["target_weekdays"]))]}
                 for p in base["programs"]]
    if not progs:
        progs = _ask_programs(interactive)
    if not v["email"] or not v["player_name"] or not progs:
        raise SystemExit("email, player name and at least one program are required")
    v["programs"] = progs

    text = render_config(v)
    tomllib.loads(text)  # sanity: valid TOML before touching the disk
    tmp = out.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    try:
        from ..config import load_config  # full validation (zones, times, keys)
        load_config(config_file=str(tmp), need_secrets=False)
    except SystemExit:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(out)
    print(f"Wrote {out.resolve()} (contains no secrets).")
    print("Next: the HUMAN stores the password (hidden prompt):  uv run pbp-bot set-password")
    print("Then: uv run pbp-bot check-credentials ; uv run pbp-bot run --dry-run ; "
          "uv run pbp-bot schedule install ; uv run pbp-bot status")
    return 0
