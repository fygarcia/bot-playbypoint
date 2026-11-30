from decimal import Decimal
from pathlib import Path

import pytest

from pbp_bot.config import ConfigError, load_config, parse_safety, parse_weekdays


def test_aliases_and_no_password_in_repr(monkeypatch, tmp_path):
    """Legacy env-only mode (no config.toml) keeps working with PLAYBYPOINT_* aliases."""
    monkeypatch.setenv("PLAYBYPOINT_EMAIL", "a@b.c")
    monkeypatch.setenv("PLAYBYPOINT_PASSWORD", "s3cret-xyz")
    cfg = load_config(str(tmp_path / "none.env"))
    assert cfg.email == "a@b.c" and cfg.password == "s3cret-xyz"
    assert "s3cret-xyz" not in repr(cfg)
    assert cfg.legacy and {p.key for p in cfg.programs} == {"morning", "weekend"}
    monkeypatch.setenv("PBP_PASSWORD", "canon")
    assert load_config(str(tmp_path / "none.env")).password == "canon"


def test_legacy_env_file_and_player(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("PBP_EMAIL=x@y.z\nPBP_PASSWORD=fromfile\nPBP_PLAYER_NAME=Pat Doe\nPBP_DATA_DIR=/tmp/pbpdata\n")
    cfg = load_config(str(env))
    assert (cfg.email, cfg.password, cfg.password_source) == ("x@y.z", "fromfile", ".env")
    assert cfg.player_name == "Pat Doe" and cfg.data_dir == Path("/tmp/pbpdata")
    assert cfg.timezone == "America/New_York" and cfg.max_charge == 0


def test_config_file_values(cfg, config_file):
    assert cfg.email == "player@example.com" and cfg.player_name == "Jane Example"
    assert cfg.data_dir == config_file.parent and cfg.config_path == config_file
    assert cfg.sign_in_url == "https://app.playbypoint.com/users/sign_in"
    assert not cfg.legacy and cfg.password_source == "missing"


def test_env_beats_config(monkeypatch, config_file):
    monkeypatch.setenv("PBP_PLAYER_NAME", "Override Name")
    assert load_config(config_file=str(config_file), need_secrets=False).player_name == "Override Name"


def test_missing_config_tells_user_to_init():
    with pytest.raises(SystemExit, match="pbp-bot init"):
        load_config()


def test_missing_password_is_fatal_for_run(config_file):
    with pytest.raises(SystemExit, match="set-password"):
        load_config(config_file=str(config_file))


@pytest.mark.parametrize("snippet,err", [
    ('[safety]\nmax_charg = "5"\n', "unknown key"),            # typo never silently ignored
    ('[bogus]\nx = 1\n', "unknown section"),
    ('[club]\ntimezone = "Mars/Base"\n', "IANA"),
    ('[booking]\nbooking_time = "25:00"\n', "HH:MM"),
    ('[booking]\nbooking_time = "00:10"\nretry_until = "00:05"\n', "retry_until"),
])
def test_invalid_configs(tmp_path, snippet, err):
    p = tmp_path / "c.toml"
    p.write_text('[account]\nemail = "a@b.c"\nplayer_name = "A"\n' + snippet)
    with pytest.raises(SystemExit, match=err):
        load_config(config_file=str(p), need_secrets=False)


def test_weekday_parsing():
    assert parse_weekdays(["Mon", "tue"]) == {0, 1}
    assert parse_weekdays("Mon-Fri") == {0, 1, 2, 3, 4}
    assert parse_weekdays(["fri-mon"]) == {4, 5, 6, 0}
    assert parse_weekdays(["Saturday"]) == {5}
    with pytest.raises(ConfigError):
        parse_weekdays(["Funday"])


def test_price_guard_cannot_be_raised_by_accident():
    assert parse_safety("0.00", False) == (Decimal("0.00"), False)
    with pytest.raises(SystemExit, match="allow_paid_bookings"):
        parse_safety("5.00", False)          # one key alone is refused
    with pytest.raises(SystemExit, match="allow_paid_bookings"):
        parse_safety("5.00", "yes")          # must be a real boolean true
    with pytest.raises(SystemExit, match="ceiling"):
        parse_safety("500", True)
    with pytest.raises(SystemExit, match="negative"):
        parse_safety("-1", True)
    assert parse_safety("5.00", True) == (Decimal("5.00"), True)
    assert parse_safety("0", True) == (Decimal("0"), False)  # flag alone does nothing


def test_shipped_example_config_is_valid(tmp_path):
    from pbp_bot.config import PROJECT_DIR
    cfg = load_config(config_file=str(PROJECT_DIR / "config.example.toml"), need_secrets=False)
    assert cfg.max_charge == 0 and not cfg.allow_paid_bookings
    assert [p.key for p in cfg.enabled_programs()] == ["morning"]
