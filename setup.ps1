# bot-playbypoint setup for Windows (PowerShell 5+).
#
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1               full walk-through
#   powershell -ExecutionPolicy Bypass -File .\setup.ps1 -InstallOnly  only install (for AI agents)
#
# The password is only ever typed by the human into the hidden `set-password` prompt.
param([switch]$InstallOnly)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }

# 1. uv (Python package/project manager; it also installs the right Python)
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Step "Installing uv"
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    $env:Path = "$env:USERPROFILE\.local\bin;$env:Path"
}
Step "uv $((uv --version).Split(' ')[1])"

# 2. Python dependencies (creates .venv from uv.lock)
Step "Installing Python dependencies"
uv sync
if ($LASTEXITCODE -ne 0) { throw "uv sync failed" }

# 3. Full Chromium (the lightweight headless shell is blocked by Cloudflare on the site)
Step "Installing Playwright Chromium"
uv run playwright install chromium
if ($LASTEXITCODE -ne 0) { throw "playwright install failed" }

$interactive = [Environment]::UserInteractive -and -not [Console]::IsInputRedirected
if ($InstallOnly -or -not $interactive) {
    Write-Host @"

Install done. Remaining steps (see AGENTS.md):
  uv run pbp-bot init                 # or non-interactive flags, writes config.toml
  uv run pbp-bot set-password         # HUMAN types the password (hidden prompt)
  uv run pbp-bot check-credentials
  uv run pbp-bot run --dry-run
  uv run pbp-bot schedule install
  uv run pbp-bot status
"@
    exit 0
}

# 4. Interactive walk-through (human at the keyboard)
if (-not (Test-Path config.toml)) { Step "Creating config.toml"; uv run pbp-bot init }
$a = Read-Host "`nStore/replace the PlayByPoint password now? [Y/n]"
if ($a -eq "" -or $a -match "^[Yy]") { uv run pbp-bot set-password }
Step "Testing sign-in"
uv run pbp-bot check-credentials
if ($LASTEXITCODE -ne 0) { Write-Host "Fix the sign-in first (set-password)."; exit 1 }
Step "Dry run (stops before CONFIRM, books nothing)"
uv run pbp-bot run --dry-run
$a = Read-Host "`nInstall the automatic schedule now? [y/N]"
if ($a -match "^[Yy]") { uv run pbp-bot schedule install }
Step "Status"
uv run pbp-bot status
