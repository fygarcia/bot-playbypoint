# bot-playbypoint

Headless auto-booker for Patch Reef open play on PlayByPoint (see `STEPS.md`, `SPEC.md`).
Runs on Linux (Debian) with Python 3.12 + Playwright Chromium, managed by `uv`.

## Install
```bash
curl -LsSf https://astral.sh/uv/install.sh | sh     # if uv missing
cd bot-playbypoint
uv sync --frozen
uv run playwright install --with-deps chromium       # full Chromium + OS libs (root/sudo for deps)
```
> Full Chromium is required: Playwright's lightweight *headless shell* gets stuck on the
> site's Cloudflare check. The code launches `channel="chromium"` in headless mode.

## Config (env vars or `.env`, chmod 600)
| Var | Required | Notes |
|---|---|---|
| `PBP_EMAIL`, `PBP_PASSWORD` | yes | `PLAYBYPOINT_EMAIL/PASSWORD` accepted as aliases |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | no | Telegram notifier; no-op when unset |
| `PBP_PLAYER_NAME` | no | default `Jane Doe` |
| `PBP_DATA_DIR` | no | where `logs/ screenshots/ captures/ state/` go (default cwd) |
| `PBP_ENV_FILE` | no | path of the env file (default `./.env`) |

## Run
```bash
uv run pbp-bot                    # scheduled mode: picks program+date from today's ET weekday, BOOKS if $0.00
uv run pbp-bot --dry-run          # everything up to Checkout, reads total, stops BEFORE Confirm
uv run pbp-bot --capture          # + full DOM & screenshot of every step in captures/<run>/
uv run pbp-bot --dry-run --date 2026-11-14 --program weekend   # test overrides
uv run pbp-bot --until 00:10 --retry-seconds 20                 # retry window (defaults)
```
Exit code 0 = BOOKED / DRY_RUN_OK / ALREADY_BOOKED / nothing to do (Fri); 1 otherwise.
Every run appends a `RESULT <STATUS> ...` line to `logs/pbp-bot.log`, saves
`screenshots/<run>-<STATUS>.png` and sends a notification.

Statuses: `BOOKED`, `DRY_RUN_OK`, `ALREADY_BOOKED`, `NOT_OPEN_YET` (retried), `FULL`
(never waitlists), `ABORT_UNSAFE` (total ≠ $0.00 or ≠ 1 session – nothing clicked), `ERROR` (retried).

## Schedule (cron, ET)
```
CRON_TZ=America/New_York
1 0 * * 6,0,1,2,3,4  cd /path/bot-playbypoint && /path/uv run pbp-bot --capture >> data/logs/cron.out 2>&1
```
(Sat, Sun, Mon, Tue, Wed → morning program +2 days; Thu → weekend program for Sat.)

## Safety
- CONFIRM is clicked in exactly one place (`flow._confirm`), only after
  `guards.check_confirm_allowed` sees every *Total charged* == `$0.00` and exactly 1 session.
- Idempotency: site `lesson_attendances` for the target session + `state/booked.json`.
- After CONFIRM the program data is reloaded to verify the booking exists.

## Tests
`uv run pytest -q`

## Rollback
- Stop: remove/comment the cron line (nothing else runs).
- Code: `git checkout <previous-commit>` then `uv sync --frozen`.
- A wrong booking must be cancelled manually on playbypoint.com (the bot never cancels).
