# AGENTS.md - install & operate bot-playbypoint (for AI coding agents)

You are helping a human install a bot that books **free** PlayByPoint open-play sessions
the moment they open (e.g. 00:01 club time, two days ahead). Read this whole file before
acting. Humans: see README.md.

## 0. Rules you must follow (non-negotiable)

1. **Never ask for, read, print, type, store or pass the password** (or the Telegram token).
   Not in chat, not in a command line, not in a file you write, not via `echo`/`printf`/heredoc.
   Do not open `.env` or read the keychain. The human types it **once** into a hidden prompt:
   `uv run pbp-bot set-password`. If your shell cannot take interactive input (the command
   exits with "needs a human at a real terminal"), tell the human to open their own terminal
   in the project folder and run exactly that one command, then continue when they say done.
2. **Never weaken safety.** Do not edit `src/pbp_bot/guards.py`, the `[safety]` section of
   `config.toml`, the single CONFIRM click in `flow._confirm`, the no-retry-after-CONFIRM rule,
   the idempotency checks, or the "never join a waitlist" rule - unless the human explicitly
   asks for that exact change in writing. Default price guard = exactly `$0.00`.
3. **Test only with `--dry-run`** (it stops before CONFIRM). A run without `--dry-run`
   really books. Only the OS scheduler should run it in booking mode.
4. Never commit `config.toml`, `.env`, `logs/`, `state/`, `screenshots/`, `captures/`
   (all gitignored). They contain personal data.
5. Respect the club: this is an unofficial tool. Do not add features that bypass booking
   limits, CAPTCHAs or the site's terms, and do not increase the request rate.
6. Do not change `RESULT <STATUS> mode= program= target= total= attempts=` log lines;
   monitors parse them (a test locks the format). `profile=<name>` is always the LAST field.
7. Court profiles: never edit the single BOOK click in `court/flow._book`, the
   "only the configured courts" rule, the waitlist (`+`) filter, the Smart Selection
   uncheck or the every-`$`-amount price check, unless the human asks in writing.

## 1. Prerequisites

- Windows 10/11, macOS 12+, or Linux (systemd or cron). Internet access.
- `git`. Python is NOT needed up front: `uv` installs Python 3.12 itself.
- A PlayByPoint account that can book the program, and the **exact** player name shown in
  the booking pop-up (the account holder or a family member on the account).
- The computer must be **on and awake at the booking time** (see section 6).

## 2. Install

```bash
git clone https://github.com/fygarcia/bot-playbypoint.git
cd bot-playbypoint
```
- **macOS / Linux:** `./setup.sh --install-only`
- **Windows (PowerShell):** `powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallOnly`

That installs `uv` if missing, runs `uv sync`, and `uv run playwright install chromium`
(full Chromium - Playwright's lightweight headless shell is blocked by Cloudflare on this site).
Linux only, if Chromium fails to launch: `sudo $(which uv) run playwright install-deps chromium`.

## 3. Configure (no secrets involved)

Ask the human (in chat) for: login **email**, **player name** exactly as in the pop-up, the
**program page URL(s)** (open the program on app.playbypoint.com, copy the address
`https://app.playbypoint.com/programs/<slug>`), which **weekdays of sessions** they want per
program, the **club's timezone**, when bookings open (default `00:01`) and how many days ahead
(default `2`). Then write `config.toml` non-interactively:

```bash
uv run pbp-bot init --non-interactive \
  --email "you@example.com" --player "Jane Doe" --timezone "America/New_York" \
  --booking-time 00:01 --days-ahead 2 \
  --program "morning=https://app.playbypoint.com/programs/<slug>@Mon-Fri" \
  --program "weekend=https://app.playbypoint.com/programs/<other-slug>@Sat"
```
If it is the same club as the bundled example (`examples/patch-reef-open-play.toml`):
`uv run pbp-bot init --non-interactive --email ... --player "..." --from-example patch-reef-open-play`.
All options are documented in `config.example.toml`. You may edit `config.toml` by hand,
except `[safety]`.

## 4. Credentials (the human does this)

Tell the human, verbatim:
> Please open a terminal in the bot-playbypoint folder and run `uv run pbp-bot set-password`.
> Type your PlayByPoint password when asked (nothing shows while typing), then tell me "done".

It goes into the OS keychain (Windows Credential Manager / macOS Keychain / Linux Secret
Service). On a machine with no keychain it offers a `.env` file restricted to the user.
Lookup order at run time: environment variables > keychain > `.env`.
Then verify (prints only OK/FAIL and where the password came from):
```bash
uv run pbp-bot check-credentials
```

## 5. Dry-run test (books nothing)

```bash
uv run pbp-bot run --dry-run                       # today's plan, stops before CONFIRM
uv run pbp-bot run --dry-run --date 2026-12-07     # a specific session date
uv run pbp-bot run --dry-run --capture             # + DOM/screenshot per step in captures/
```
Expected results: `DRY_RUN_OK` (reached checkout, total $0.00), `ALREADY_BOOKED`, or
`NOT_OPEN_YET` (the date isn't bookable yet - normal outside the booking window; on
PlayByPoint an account holding its next allowed booking sees future dates as "booked").
`ABORT_UNSAFE` means the total wasn't $0.00 or the session count wasn't 1: stop and tell the human.

## 6. Schedule

```bash
uv run pbp-bot schedule show       # preview; converts club time to this computer's time
uv run pbp-bot schedule install
```
- **Windows:** Task Scheduler task `bot-playbypoint`, runs while the user is logged on
  (locked screen is fine) so it can read Credential Manager; wakes the PC if wake timers are
  allowed (Power Options > Sleep > Allow wake timers > Enable). For "run whether logged on or
  not": `uv run pbp-bot schedule install --windows-logged-off` - the human types their
  *Windows* password into the schtasks prompt. Laptops: keep plugged in.
- **macOS:** LaunchAgent `~/Library/LaunchAgents/com.bot-playbypoint.plist`. A sleeping Mac
  will NOT run it on time. Have the human run once:
  `sudo pmset repeat wakeorpoweron MTWRFSU 23:55:00` (adjust to ~5 min before booking time).
- **Linux:** systemd user timer (uses the club timezone directly) or a crontab block. To run
  while logged out: `loginctl enable-linger $USER`.
- Remove with `uv run pbp-bot schedule remove`.

## 7. Verify

```bash
uv run pbp-bot status
```
Shows health (OK/ATTENTION + reasons), enabled programs, schedule, whether the OS scheduler
entry is really installed, next runs, password source (never the value), last run, last
booking and recent errors. Every run also rewrites `STATUS.md` in the data folder.
Logs: `logs/pbp-bot.log` (rotating, 1 MB x 5). History: `state/runs.json`.

## 8. Troubleshooting

| Symptom | Fix |
|---|---|
| `ERROR ... Timeout` at sign-in / Cloudflare page | Re-run `uv run playwright install chromium` (full Chromium needed). Retry later; residential IPs work best. |
| `FAIL: sign-in did not complete` | Human re-runs `uv run pbp-bot set-password`. |
| `Password: missing` in status | Human runs `set-password`. On Linux with no keyring: answer `y` to the `.env` fallback. |
| Linux keyring errors / hangs | `PBP_KEYRING=off` and use the `.env` fallback (`set-password --store env`). |
| Runs at the wrong hour | `club.timezone` must be the club's zone. If the PC is in another zone with different DST rules, re-run `schedule install` after DST changes (status warns). |
| Scheduled run never happened | Computer asleep/off; check `status` (scheduler installed?) and power settings (section 6). |
| `NOT_OPEN_YET` every night | Wrong `days_ahead`/weekdays, or the account already holds its maximum upcoming bookings. |
| `FULL` | Session full; the bot never joins a waitlist. |
| `player_name is not set` / player not found | Use the exact name from the booking pop-up. |
| `LOCKED` | Another bot run was in progress (`state/run.lock`). A lock older than 2 h is ignored automatically. |
| Status says `.env` readable by others | `chmod 600 .env` (macOS/Linux). |
| `CONFIRM_CLICKED_UNVERIFIED` | Check the bookings page by hand; the bot will not retry that date. |

## 9. Update

```bash
git pull
uv sync
uv run playwright install chromium
uv run pytest -q
uv run pbp-bot schedule install   # re-register in case the command changed
uv run pbp-bot status
```

## 10. More accounts / court reservations

See README "Several accounts and court reservations" and `examples/court-profile.toml`.
Ask the human for the profile's login email (or env var), facility slug, weekday, start/end,
court preference list and guest names; write the `[[profiles]]` table (config.toml or a
gitignored `profiles.local.toml` named by `PBP_PROFILES_FILE`). The password: the human runs
`uv run pbp-bot set-password --profile NAME`, or a server sets `PBP_<NAME>_PASSWORD` in its
env file. Lotus courts unlock at 07:00 Eastern, 4 calendar days ahead (the day shows in the
strip after midnight but stays locked behind a countdown until 07:00): use
`booking_time = "07:00"`, `retry_until = "07:10"`. Profiles may use different booking times;
the scheduler fires at each one and `run` only tries profiles that are due. Test: `uv run pbp-bot run --dry-run --profile NAME --date YYYY-MM-DD --capture`
(expect `DRY_RUN_OK`, `NOT_OPEN_YET`, `ALREADY_BOOKED` or `NO_COURT`).

## Reference

Commands: `run` (default) `[--dry-run] [--capture] [--date YYYY-MM-DD] [--program KEY] [--profile NAME]`,
`init`, `set-password [--store env] [--telegram]`, `forget-password`, `check-credentials`,
`status`, `schedule install|remove|show`. Global: `--config PATH`, `--env-file PATH`.
Exit code 0 = BOOKED / DRY_RUN_OK / ALREADY_BOOKED / nothing to do; 1 otherwise.
Code map: `src/pbp_bot/` - `flow.py` (open-play browser steps, single CONFIRM),
`profiles.py` (accounts / kinds), `court/` (`parsing.py` pure parsers, `flow.py` court steps, single BOOK), `guards.py` (price/session
guard), `idempotency.py`, `schedule.py` (date rules), `config.py`, `credentials.py`,
`commands/`, `scheduler/` (windows/macos/linux), `reporting/` (logs, history, STATUS.md).
