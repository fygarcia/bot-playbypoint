# PLAN

1. Explore live site with headless Chromium (box, Linux) – done Nov 4 2026.
   - Cloudflare challenge blocks Playwright's *headless shell*; full Chromium
     (`channel="chromium"`, new headless) passes.
   - Booking modal = React `ClinicStepper`, 3 panes (player / date / checkout), all
     pre-rendered; active pane = `.TabStepperItem.active`. Modal root carries
     `data-react-props` JSON with `sessions` and `lesson_attendances` (used for idempotency).
2. Modules (`src/pbp_bot/`):
   - `schedule.py` – pure weekday→program/target logic.
   - `guards.py` – $0.00 hard stop.
   - `idempotency.py` – site + local-state booking detection.
   - `config.py` – env/.env loading (PBP_* canonical, PLAYBYPOINT_* aliases).
   - `notifier.py` – Telegram or no-op.
   - `flow.py` – Playwright steps, capture recorder, the single CONFIRM click.
   - `cli.py` – args, retry loop, logging, notify.
3. Tests: schedule, guards, idempotency, config, checkout DOM parsing.
4. Live dry-runs both programs; Codex reviews (plan + safety).
5. git → GitHub repo `fygarcia/bot-playbypoint`, main.
6. Hand-off for server deploy (systemd timer).
