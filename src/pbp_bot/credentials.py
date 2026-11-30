"""Secret storage and lookup (site password, optional Telegram bot token).

Lookup order (first non-empty wins):
    1. environment variable   PBP_PASSWORD (alias PLAYBYPOINT_PASSWORD) / TELEGRAM_BOT_TOKEN
    2. OS keychain            via the `keyring` library: Windows Credential Manager,
                              macOS Keychain, Linux Secret Service (GNOME Keyring / KWallet)
    3. .env file              gitignored, chmod 600 where the OS supports it

Rules enforced here:
  * secrets are only ever *typed by a human* (getpass in commands/secrets_cmd.py);
  * no function in this module prints or logs a secret value - callers get the value
    plus a short "source" label (env / keychain / .env / missing) for status output;
  * any keychain problem (no backend on a headless server, locked keyring, ...) is
    treated as "not in keychain", never as a crash. Set PBP_KEYRING=off to skip it.
"""
from __future__ import annotations

import logging
import os
import re
import stat
from pathlib import Path

log = logging.getLogger("pbp")

SERVICE = "bot-playbypoint"              # keychain "service" name
TELEGRAM_USER = "telegram-bot-token"     # keychain "username" for the Telegram token
PASSWORD_ENV = ("PBP_PASSWORD", "PLAYBYPOINT_PASSWORD")
TELEGRAM_ENV = ("TELEGRAM_BOT_TOKEN",)


# --------------------------------------------------------------------------- keychain
def keyring_enabled() -> bool:
    return os.environ.get("PBP_KEYRING", "").lower() not in ("off", "0", "false", "no")


def _keyring():
    """Import keyring lazily; returns None when unavailable or disabled."""
    if not keyring_enabled():
        return None
    try:
        import keyring  # noqa: PLC0415
        return keyring
    except Exception:  # pragma: no cover - only if the dependency is missing
        return None


def keyring_backend_name() -> str:
    kr = _keyring()
    if kr is None:
        return "disabled" if not keyring_enabled() else "not installed"
    try:
        b = kr.get_keyring()
        name = f"{type(b).__module__}.{type(b).__name__}"
        if "fail" in name.lower() or "null" in name.lower():
            return f"unavailable ({type(b).__name__})"
        return type(b).__name__
    except Exception as e:
        return f"unavailable ({type(e).__name__})"


def keyring_get(user: str) -> str:
    kr = _keyring()
    if kr is None or not user:
        return ""
    try:
        return kr.get_password(SERVICE, user) or ""
    except Exception as e:  # no backend / locked / dbus missing -> just "not there"
        log.debug("keychain read skipped: %s", type(e).__name__)
        return ""


def keyring_set(user: str, secret: str) -> None:
    """Store a secret. Raises RuntimeError (without the secret) when no keychain works."""
    kr = _keyring()
    if kr is None:
        raise RuntimeError("keychain disabled or keyring not installed")
    try:
        kr.set_password(SERVICE, user, secret)
    except Exception as e:
        raise RuntimeError(f"keychain unavailable: {type(e).__name__}") from None
    if keyring_get(user) != secret:  # read back so we never claim success falsely
        raise RuntimeError("keychain write could not be verified")


def keyring_delete(user: str) -> bool:
    kr = _keyring()
    if kr is None:
        return False
    try:
        kr.delete_password(SERVICE, user)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- resolution
def _resolve(env_names: tuple, keyring_user: str, dot: dict) -> tuple[str, str]:
    for n in env_names:
        if os.environ.get(n):
            return os.environ[n], "env"
    v = keyring_get(keyring_user)
    if v:
        return v, "keychain"
    for n in env_names:
        if dot.get(n):
            return dot[n], ".env"
    return "", "missing"


def resolve_password(email: str, dot: dict) -> tuple[str, str]:
    """Return (password, source). The keychain entry is keyed by the account email."""
    return _resolve(PASSWORD_ENV, email, dot)


def resolve_secret(env_names: tuple, keyring_user: str, dot: dict) -> tuple[str, str]:
    """(secret, source) for a profile: env vars > keychain entry `keyring_user` > .env."""
    return _resolve(tuple(env_names), keyring_user, dot)


def resolve_telegram_token(dot: dict) -> tuple[str, str]:
    return _resolve(TELEGRAM_ENV, TELEGRAM_USER, dot)


# --------------------------------------------------------------------------- .env fallback
def _quote(value: str) -> str:
    """Single-quoted dotenv value; python-dotenv un-escapes \\\\ and \\' inside it."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def write_env_secret(env_path: Path, name: str, secret: str) -> None:
    """Insert/replace NAME=... in the .env file and restrict it to the owner (chmod 600)."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    pat = re.compile(rf"^\s*(export\s+)?{re.escape(name)}\s*=")
    lines = [ln for ln in lines if not pat.match(ln)]
    lines.append(f"{name}={_quote(secret)}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    # Create with owner-only permissions before writing the secret into it.
    fd = os.open(env_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    restrict_permissions(env_path)


def remove_env_secret(env_path: Path, name: str) -> bool:
    if not env_path.exists():
        return False
    lines = env_path.read_text(encoding="utf-8").splitlines()
    pat = re.compile(rf"^\s*(export\s+)?{re.escape(name)}\s*=")
    kept = [ln for ln in lines if not pat.match(ln)]
    if len(kept) == len(lines):
        return False
    env_path.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    return True


def restrict_permissions(path: Path) -> None:
    """chmod 600 on POSIX. On Windows the file stays in the user's profile/project ACLs."""
    if os.name == "posix":
        try:
            os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass


def env_file_is_private(path: Path) -> bool | None:
    """True/False on POSIX (group/other bits clear?), None where not applicable."""
    if os.name != "posix" or not path.exists():
        return None
    return (path.stat().st_mode & 0o077) == 0
