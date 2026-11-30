#!/usr/bin/env bash
# bot-playbypoint setup for macOS and Linux.
#
#   ./setup.sh            install everything, then (in a real terminal) walk through
#                         init -> set-password -> check-credentials -> dry run -> schedule
#   ./setup.sh --install-only   only install uv, Python deps and Chromium (for AI agents)
#
# The password is only ever typed by the human into the hidden `set-password` prompt.
set -euo pipefail
cd "$(dirname "$0")"

INSTALL_ONLY=0
[[ "${1:-}" == "--install-only" ]] && INSTALL_ONLY=1

step() { printf '\n==> %s\n' "$*"; }

# 1. uv (Python package/project manager; it also installs the right Python)
if ! command -v uv >/dev/null 2>&1; then
  step "Installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
step "uv $(uv --version | cut -d' ' -f2)"

# 2. Python dependencies (creates .venv from uv.lock)
step "Installing Python dependencies"
uv sync

# 3. Full Chromium (the lightweight headless shell is blocked by Cloudflare on the site)
step "Installing Playwright Chromium"
uv run playwright install chromium
if [[ "$(uname -s)" == "Linux" ]]; then
  echo "Linux: if Chromium fails to start, install its system libraries once with:"
  echo "    sudo $(command -v uv) run playwright install-deps chromium"
fi

if [[ $INSTALL_ONLY -eq 1 || ! -t 0 ]]; then
  cat <<'MSG'

Install done. Remaining steps (see AGENTS.md):
  uv run pbp-bot init                 # or non-interactive flags, writes config.toml
  uv run pbp-bot set-password         # HUMAN types the password (hidden prompt)
  uv run pbp-bot check-credentials
  uv run pbp-bot run --dry-run
  uv run pbp-bot schedule install
  uv run pbp-bot status
MSG
  exit 0
fi

# 4. Interactive walk-through (human at the keyboard)
[[ -f config.toml ]] || { step "Creating config.toml"; uv run pbp-bot init; }
read -r -p $'\nStore/replace the PlayByPoint password now? [Y/n] ' a
[[ "${a:-y}" =~ ^[Yy] ]] && uv run pbp-bot set-password
step "Testing sign-in"
uv run pbp-bot check-credentials || { echo "Fix the sign-in first (set-password)."; exit 1; }
step "Dry run (stops before CONFIRM, books nothing)"
uv run pbp-bot run --dry-run || true
read -r -p $'\nInstall the automatic schedule now? [y/N] ' a
[[ "${a:-n}" =~ ^[Yy] ]] && uv run pbp-bot schedule install
step "Status"
uv run pbp-bot status
