"""Credential resolution order (env > keychain > .env) with a fake keyring backend."""
import os
import sys
import types

import pytest
from dotenv import dotenv_values

from pbp_bot import credentials
from pbp_bot.config import load_config


class FakeKeyring(types.ModuleType):
    def __init__(self, fail=False):
        super().__init__("keyring")
        self.store, self.fail = {}, fail

    def get_password(self, service, user):
        if self.fail:
            raise RuntimeError("no backend")
        return self.store.get((service, user))

    def set_password(self, service, user, pw):
        if self.fail:
            raise RuntimeError("no backend")
        self.store[(service, user)] = pw

    def delete_password(self, service, user):
        self.store.pop((service, user))

    def get_keyring(self):
        return object()


@pytest.fixture
def fake_kr(monkeypatch):
    kr = FakeKeyring()
    monkeypatch.setitem(sys.modules, "keyring", kr)
    monkeypatch.delenv("PBP_KEYRING", raising=False)
    return kr


def test_order_env_then_keychain_then_dotenv(fake_kr, monkeypatch):
    dot = {"PBP_PASSWORD": "from-dotenv"}
    assert credentials.resolve_password("a@b.c", dot) == ("from-dotenv", ".env")
    fake_kr.store[("bot-playbypoint", "a@b.c")] = "from-keychain"
    assert credentials.resolve_password("a@b.c", dot) == ("from-keychain", "keychain")
    monkeypatch.setenv("PLAYBYPOINT_PASSWORD", "from-alias")
    assert credentials.resolve_password("a@b.c", dot) == ("from-alias", "env")
    monkeypatch.setenv("PBP_PASSWORD", "from-env")
    assert credentials.resolve_password("a@b.c", dot) == ("from-env", "env")


def test_keychain_failure_is_not_a_crash(monkeypatch):
    monkeypatch.setitem(sys.modules, "keyring", FakeKeyring(fail=True))
    monkeypatch.delenv("PBP_KEYRING", raising=False)
    assert credentials.resolve_password("a@b.c", {}) == ("", "missing")
    with pytest.raises(RuntimeError) as e:
        credentials.keyring_set("a@b.c", "pw-value")
    assert "pw-value" not in str(e.value)


def test_keyring_off_switch(fake_kr, monkeypatch):
    fake_kr.store[("bot-playbypoint", "a@b.c")] = "kc"
    monkeypatch.setenv("PBP_KEYRING", "off")
    assert credentials.resolve_password("a@b.c", {}) == ("", "missing")


def test_keyring_set_roundtrip(fake_kr):
    credentials.keyring_set("a@b.c", "pw")
    assert credentials.keyring_get("a@b.c") == "pw"
    assert credentials.keyring_delete("a@b.c") and credentials.keyring_get("a@b.c") == ""


@pytest.mark.parametrize("secret", ["simple", "with space", "q'uote", 'd"q', "back\\slash", "#hash=eq$"])
def test_env_file_roundtrip_and_permissions(tmp_path, secret):
    env = tmp_path / ".env"
    env.write_text("PBP_EMAIL=a@b.c\nPBP_PASSWORD=old\n")
    credentials.write_env_secret(env, "PBP_PASSWORD", secret)
    vals = dotenv_values(env)
    assert vals["PBP_PASSWORD"] == secret and vals["PBP_EMAIL"] == "a@b.c"
    if os.name == "posix":
        assert credentials.env_file_is_private(env)
    assert credentials.remove_env_secret(env, "PBP_PASSWORD")
    assert "PBP_PASSWORD" not in dotenv_values(env)


def test_config_uses_keychain_password(fake_kr, config_file):
    fake_kr.store[("bot-playbypoint", "player@example.com")] = "kc-secret"
    cfg = load_config(config_file=str(config_file))
    assert cfg.password == "kc-secret" and cfg.password_source == "keychain"
    assert "kc-secret" not in repr(cfg)


def test_set_password_refuses_without_tty(monkeypatch, config_file, capsys):
    """An AI agent's non-interactive shell gets a clear 'ask the human' message."""
    from pbp_bot.cli import main
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert main(["set-password", "--config", str(config_file)]) == 2
    assert "ask the user" in capsys.readouterr().err
