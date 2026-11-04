"""Configuration from environment (optionally a .env file). Secrets are never logged."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


def _first(*names: str) -> str:
    for n in names:
        v = os.environ.get(n)
        if v:
            return v
    return ""


@dataclass
class Config:
    email: str
    password: str = field(repr=False)  # never in repr/logs
    telegram_token: str = field(repr=False, default="")
    telegram_chat_id: str = ""
    player_name: str = "Jane Doe"
    data_dir: Path = Path(".")

    @property
    def screenshots(self) -> Path:
        return self.data_dir / "screenshots"

    @property
    def captures(self) -> Path:
        return self.data_dir / "captures"

    @property
    def logs(self) -> Path:
        return self.data_dir / "logs"

    @property
    def state_file(self) -> Path:
        return self.data_dir / "state" / "booked.json"


def load_config(env_file: str | None = None) -> Config:
    # Real env wins over the file. Default file: PBP_ENV_FILE or ./.env
    load_dotenv(env_file or os.environ.get("PBP_ENV_FILE") or ".env", override=False)
    cfg = Config(
        # PBP_* are canonical; PLAYBYPOINT_* accepted as legacy aliases.
        email=_first("PBP_EMAIL", "PLAYBYPOINT_EMAIL"),
        password=_first("PBP_PASSWORD", "PLAYBYPOINT_PASSWORD"),
        telegram_token=_first("TELEGRAM_BOT_TOKEN"),
        telegram_chat_id=_first("TELEGRAM_CHAT_ID"),
        player_name=os.environ.get("PBP_PLAYER_NAME", "Jane Doe"),
        data_dir=Path(os.environ.get("PBP_DATA_DIR", ".")),
    )
    if not cfg.email or not cfg.password:
        raise SystemExit("PBP_EMAIL / PBP_PASSWORD not set (env or .env)")
    return cfg
