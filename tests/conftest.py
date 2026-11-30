"""Shared fixtures: an isolated environment (no real secrets, no real keychain) and a
config built from the bundled example profile with a fake account."""
import os

import pytest

from pbp_bot.config import LEGACY_PROFILE, load_config

FAKE_ACCOUNT = '[account]\nemail = "player@example.com"\nplayer_name = "Jane Example"\n\n'


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    for k in list(os.environ):
        if k.startswith(("PBP_", "PLAYBYPOINT_", "TELEGRAM_")):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PBP_KEYRING", "off")  # tests never touch the real keychain
    monkeypatch.chdir(tmp_path)               # no stray ./config.toml or ./.env
    yield


@pytest.fixture
def config_file(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(FAKE_ACCOUNT + LEGACY_PROFILE.read_text(encoding="utf-8"), encoding="utf-8")
    return p


@pytest.fixture
def cfg(config_file):
    return load_config(config_file=str(config_file), need_secrets=False)
