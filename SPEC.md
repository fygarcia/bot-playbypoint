# SPEC - bot-playbypoint

Source of truth for the booking procedure: `STEPS.md`.

## Goal
At the club's booking time (e.g. 00:01 club time) book a configured player into one or
more PlayByPoint programs `days_ahead` days ahead, only if free ($0.00), unattended, on
the user's own computer (Windows, macOS, Linux) or a server.

## v0.2 (shareable release) requirements
1. **Generic config** (`config.toml`, example `config.example.toml`): account email, player
   name, site URL, club timezone, book button text, programs (key, name, URL, target
   weekdays, enabled), booking time, days ahead, retry window, price guard, Telegram chat id.
   No personal or club values in code. Unknown keys are errors.
2. **Credentials**: typed by the human only (getpass) via `pbp-bot set-password`; stored in
   the OS keychain (`keyring`), fallback gitignored `.env` chmod 600. Lookup env > keychain >
   .env. Never printed/logged (log redaction filter); status shows only the source.
   AI agents must never handle the password (AGENTS.md).
3. **Status at a glance**: `pbp-bot status` + `STATUS.md` regenerated every run (health,
   programs, schedule, OS scheduler installed?, next runs, last run/booking, recent errors);
   run history `state/runs.json`; rotating `logs/pbp-bot.log`.
4. **Scheduling**: `pbp-bot schedule install|remove|show` for Task Scheduler, launchd,
   systemd user timer / cron; club time converted to local time; setup.ps1 / setup.sh.
5. **Backward compatibility**: no config.toml + env vars -> legacy mode with the bundled
   example profile; same RESULT line format, statuses, exit codes, state files.
   Exception: `PBP_PLAYER_NAME` is now required in legacy mode (no personal default in code).

## Safety requirements (unchanged)
1. **Hard stop**: click CONFIRM only if every *Total charged* value (summary row and footer)
   parses to <= the price guard **and** exactly 1 session is in the summary. Guard default
   is exactly `$0.00`; raising it needs `max_charge > 0` AND `allow_paid_bookings = true`,
   ceiling $100, warning in every log/status. Unparsable / missing = abort.
2. **Idempotent**: skip if the program data (`lesson_attendances`) or the local state file
   shows a booking for that date.
3. Never join a waitlist. CONFIRM clicked at most once per run, never retried afterwards.
4. `--dry-run` goes up to Checkout, reads the total and stops before CONFIRM.

## Operational
- Retry every `retry_seconds` from the booking time until `retry_until` while not open.
- Each profile has its own `booking_time`; the OS scheduler fires at every distinct time and a
  scheduled run (no `--date` / `--until`) skips profiles whose window has not opened (or, when
  another profile's window is open, has already closed). Lotus courts: 07:00 Eastern, 4 calendar
  days ahead (the day is listed after midnight but locked behind a countdown until 07:00; the
  countdown counts as `NOT_OPEN_YET`).
- Each run: screenshot, `RESULT <STATUS> mode= program= target= total= attempts= ...` log
  line (format locked by tests; external monitors parse it), history record, STATUS.md,
  optional Telegram note.
- `--capture`: full DOM + screenshot at every step. Overrides: `--date`, `--program`.
