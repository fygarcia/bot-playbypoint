# bot-playbypoint

Books **free** PlayByPoint open-play sessions automatically, the moment they open
(for example at 00:01 club time, two days ahead), on Windows, macOS or Linux.

- Works for any PlayByPoint club/program: everything personal lives in `config.toml`.
- Your password is typed once by you into a hidden prompt and kept in the OS keychain.
- Hard safety: it clicks CONFIRM only if the total is exactly **$0.00** and exactly one
  session is selected; it never joins a waitlist and never books the same date twice.
- `pbp-bot status` shows at a glance what is enabled, the schedule, the last runs and errors.

> Using an AI coding agent (Claude Code, Codex, Cursor...)? Point it at **AGENTS.md**.

> **Disclaimer.** This is an unofficial personal automation. It is not affiliated with,
> endorsed by or supported by PlayByPoint or any club. Use it at your own risk and follow
> your club's and PlayByPoint's terms of use and booking rules. By default it only ever
> confirms bookings whose total is exactly **$0.00**; it never pays, never joins waitlists
> and never cancels. You are responsible for every booking made with your account.

## Quick start

**macOS / Linux**
```bash
git clone https://github.com/fygarcia/bot-playbypoint.git && cd bot-playbypoint
./setup.sh
```
**Windows (PowerShell)**
```powershell
git clone https://github.com/fygarcia/bot-playbypoint.git; cd bot-playbypoint
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```
The setup installs `uv`, Python packages and Chromium, then walks you through:
`init` (your email, player name, program links, days) -> `set-password` (hidden) ->
`check-credentials` -> a dry run (books nothing) -> `schedule install` -> `status`.

## Everyday commands
```bash
uv run pbp-bot status                 # health, schedule, next runs, last results, errors
uv run pbp-bot run --dry-run          # test up to checkout, stops before CONFIRM
uv run pbp-bot schedule show|install|remove
uv run pbp-bot set-password           # change the stored password
uv run pbp-bot check-credentials      # test sign-in (prints no secrets)
uv run pbp-bot run --dry-run --profile NAME --date YYYY-MM-DD   # one profile, one date
```
`STATUS.md` (refreshed after every run) and `logs/pbp-bot.log` (rotating) sit in the project
folder (or `[paths] data_dir`). Every run logs one line:
`RESULT <STATUS> mode=<BOOK|DRY-RUN> program=<key> target=<date> total=<$> attempts=<n> detail=... screenshot=... profile=<name>`
(`profile=` is always the last field; `default` = the top-level account. For a court
profile `program=` is the profile name.)

Statuses: `BOOKED`, `DRY_RUN_OK`, `ALREADY_BOOKED`, `NOT_OPEN_YET` (retried until
`retry_until`), `FULL` (never waitlists), `ABORT_UNSAFE` (total not $0.00 or not 1 session -
nothing clicked), `CONFIRM_CLICKED_UNVERIFIED` (check by hand; never retried), `ERROR` (retried),
`NOTHING_TO_DO`, `LOCKED` (another run of the bot was already running; nothing done),
`NO_COURT` (court profiles: none of the preferred courts is offered; no other court is booked).

## Several accounts and court reservations (profiles)
The top-level `[account]` + `[[programs]]` (or the legacy env vars) are the **default**
profile. Add more with `[[profiles]]` tables - in `config.toml`, or in a separate file
named by `PBP_PROFILES_FILE` (keep it out of git: `profiles.local.toml` is gitignored).

- `kind = "open_play"`: register `player_name` for sessions of one program `url`.
- `kind = "court"`: reserve a court at `/book/<facility>` every `weekdays` from `start` to
  `end` (30-minute steps), trying `courts` in order (never any other court), with
  `guests` added next to the account holder. See `examples/court-profile.toml`.

Each profile has its own login: env `PBP_<NAME>_EMAIL` / `PBP_<NAME>_PASSWORD` (or set
`email_env` / `password_env`), then the keychain (`set-password --profile NAME`), then `.env`.
Each has its own `days_ahead`, `retry_until`, `retry_seconds`, run lock
(`state/run-<name>.lock`), local booked state and history, and its own `booking_time`.
One OS scheduler entry runs them all: it fires at every distinct `booking_time` (one
trigger / `OnCalendar` line per time, on the weekdays that time is needed), and a
scheduled `pbp-bot run` only tries profiles whose window (`booking_time` .. `retry_until`)
is open, so a 00:01 open-play profile and a 07:00 court profile coexist. `--date` or
`--until` overrides that (manual runs at any hour). A profile with a missing login logs
`RESULT ERROR ... profile=<name>` and never blocks the others. Plans that are not open
yet are retried round-robin, so one profile waiting never delays another.

Lotus Racquet Center courts open at **7:00 AM Eastern, 4 calendar days ahead**
(`booking_time = "07:00"`): the new day may appear in the date strip after midnight, but
its slots stay locked behind a "Booking for this day will open in: HH h : MM m : SS s"
countdown until 07:00. The bot treats that countdown as `NOT_OPEN_YET` and keeps retrying.

Court flow (verified on the live site, Nov 2026): date strip -> type -> two 30-min slots
(`Time Selected: ...` checked; waitlist `+` slots never clicked) -> preferred court ->
number of players -> add + rename guest(s) -> checkout: `Smart Selection | Next Available
Court` is unchecked, the summary time and **every** `$` amount are checked against the price
guard -> `BOOK` (one click, books at once; `--dry-run` stops before it).

## Configuration
See `config.example.toml` (every option explained). Secrets are never in it.

| Secret | Where it can live (first match wins) |
|---|---|
| PlayByPoint password | env `PBP_PASSWORD` > OS keychain (`set-password`) > `.env` (`set-password --store env`) |
| Telegram bot token (optional) | env `TELEGRAM_BOT_TOKEN` > keychain (`set-password --telegram`) > `.env` |

Env overrides for settings: `PBP_EMAIL`, `PBP_PLAYER_NAME`, `PBP_DATA_DIR`, `PBP_CONFIG`,
`PBP_ENV_FILE`, `PBP_PROFILES_FILE`, `TELEGRAM_CHAT_ID`, `PBP_KEYRING=off`.
Per profile: `PBP_<NAME>_EMAIL`, `PBP_<NAME>_PASSWORD` (name upper-cased, `-` -> `_`).

**Legacy env-only installs** (no `config.toml`, `PBP_EMAIL`/`PBP_PASSWORD` or the
`PLAYBYPOINT_*` aliases set) keep working with the bundled `examples/patch-reef-open-play.toml`
profile; they must set `PBP_PLAYER_NAME` (there is no built-in default player any more).

## Keep the computer awake
The scheduler can only run if the computer is on at the booking time.
- Windows: allow wake timers (Power Options > Sleep > Allow wake timers). Laptops plugged in.
- macOS: `sudo pmset repeat wakeorpoweron MTWRFSU 23:55:00`.
- Linux: no suspend at that time; `loginctl enable-linger $USER` for user timers.

## Development
```bash
uv run pytest -q
```
Code: `src/pbp_bot/` - `flow.py` (browser steps, the only CONFIRM click), `guards.py`,
`idempotency.py`, `schedule.py`, `config.py`, `credentials.py`, `commands/`, `scheduler/`,
`reporting/`. Specs: `SPEC.md`, `PLAN.md`, `STEPS.md`.

## License
MIT - see [LICENSE](LICENSE). Provided as is, without warranty.

## Rollback / stop
- Stop: `uv run pbp-bot schedule remove`.
- Code: `git checkout <previous-commit>` then `uv sync`.
- A wrong booking must be cancelled manually on playbypoint.com (the bot never cancels).
