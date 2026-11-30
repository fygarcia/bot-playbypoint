# PLAN

## v0.1 (Nov 4 2026) - done
1. Explore live site with headless Chromium. Cloudflare blocks Playwright's *headless shell*;
   full Chromium (`channel="chromium"`, new headless) passes. Booking modal = React
   `ClinicStepper`, 3 panes; `data-react-props` JSON carries `sessions` and
   `lesson_attendances` (idempotency).
2. Modules: schedule, guards, idempotency, config, notifier, flow, cli. Tests. Codex review.
3. Server deploy (home server, systemd timer). First live booking Nov 5 2026 ($0.00).

## v0.2 (Nov 29 2026) - shareable, cross-platform
- `config.py`: TOML config + env overrides + legacy mode; strict key validation; two-key
  price guard (`parse_safety`).
- `credentials.py`: keyring/.env storage and lookup order; no secret output.
- `commands/`: `run` (default), `init`, `set-password`, `forget-password`,
  `check-credentials`, `status`, `schedule`.
- `scheduler/`: `windows.py` (task XML via schtasks, WakeToRun, InteractiveToken or
  Password logon), `macos.py` (LaunchAgent plist), `linux.py` (systemd user timer with
  club TZ in OnCalendar, cron fallback); `base.py` converts club time to local time and
  warns on DST-rule mismatch.
- `reporting/`: rotating log + redaction, run history, STATUS.md renderer.
- Docs: AGENTS.md (AI agent install guide), CLAUDE.md -> AGENTS.md, README, config/env examples,
  setup.sh / setup.ps1.
- Tests: config, credentials (fake keyring), guard, status, next runs, scheduler artifacts,
  CLI end-to-end with mocked browser, RESULT format lock.
- Review: Codex (gpt-6-astra, high, read-only). Live check: `--dry-run` only.
- Server copy: not redeployed by this change; see the redeploy checklist in the hand-off.
