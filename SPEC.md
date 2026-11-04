# SPEC – PlayByPoint auto-booking minion

Source of truth: `STEPS.md`.

## Goal
At 00:01 ET book Jane Doe into Patch Reef open play two days ahead, for free
(member price $0.00), unattended on a Linux server, no PC dependency.

| Run day (ET, 00:01) | Program | Target |
|---|---|---|
| Sat | morning-open-play-mon-fri-7-30am-12pm | Mon |
| Sun | morning | Tue |
| Mon | morning | Wed |
| Tue | morning | Thu |
| Wed | morning | Fri |
| Thu | weekend-open-play-7-30am-1pm | Sat |
| Fri | – nothing – | |

## Flow
login (`/users/sign_in`) → program page → **BOOK THIS OPEN PLAY** → select player →
Next → select target date card → Next → Checkout → read *Total charged* → CONFIRM.

## Safety requirements
1. **Hard stop**: click CONFIRM only if every *Total charged* value on the checkout
   (summary row and footer) parses to exactly `$0.00` **and** exactly 1 session is in the summary.
   Unparsable / missing = abort.
2. **Idempotent**: skip if the program data (`lesson_attendances` for the target session)
   or the local state file shows a booking for that date.
3. Never join a waitlist (full cards are skipped).
4. `--dry-run` goes up to Checkout, reads the total and stops before CONFIRM.
5. Credentials only from env / `.env`; never logged or committed.

## Operational
- Retry every ~20 s from 00:01 until 00:10 ET while the date is not yet selectable.
- Each run: screenshot, log line (`logs/pbp-bot.log`, `RESULT ...`), Telegram note (no-op if unset).
- `--capture`: full DOM + screenshot at every step (combinable with booking mode).
- Overrides: `--date YYYY-MM-DD`, `--program morning|weekend`.
