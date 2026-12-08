"""Profiles: the default (legacy) profile stays as before; [[profiles]] add accounts."""
from datetime import date, datetime, time

import pytest

from pbp_bot.config import ConfigError, load_config
from pbp_bot.schedule import next_runs, plan_for_date, plan_profiles, run_weekdays

COURT = '''
[[profiles]]
name = "partner"
kind = "court"
facility = "lotus-racquet-center"
sport = "Pickleball"
weekdays = ["Wed"]
start = "17:00"
end = "18:00"
courts = ["Pickleball 1", "Pickleball 3"]
guests = ["Guest Name"]
days_ahead = 4
'''


@pytest.fixture
def multi(config_file):
    config_file.write_text(config_file.read_text() + COURT)
    return config_file


def test_default_profile_only_when_no_profiles(cfg):
    assert [p.name for p in cfg.profiles] == ["default"]
    d = cfg.profiles[0]
    assert d.cfg is cfg and d.kind == "open_play" and d.is_default


def test_legacy_env_vars_still_make_the_default_profile(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAYBYPOINT_EMAIL", "a@b.c")
    monkeypatch.setenv("PLAYBYPOINT_PASSWORD", "s3cret-xyz")
    monkeypatch.setenv("PBP_PLAYER_NAME", "Jane Doe")
    cfg = load_config(str(tmp_path / "none.env"))
    assert cfg.legacy and [p.name for p in cfg.profiles] == ["default"]
    d = cfg.profile("default")
    assert (d.cfg.email, d.cfg.player_name) == ("a@b.c", "Jane Doe") and d.has_credentials()
    plans = plan_profiles(cfg, date(2026, 11, 14))  # Sat run -> Mon morning
    assert [(p.label, p.target.isoformat()) for p in plans] == [("morning", "2026-11-16")]


def test_court_profile_parsed_with_default_env_names(monkeypatch, multi):
    monkeypatch.setenv("PBP_PARTNER_EMAIL", "partner@example.com")
    monkeypatch.setenv("PBP_PARTNER_PASSWORD", "pw-partner-1")
    cfg = load_config(config_file=str(multi), need_secrets=False)
    p = cfg.profile("partner")
    assert p.kind == "court" and p.email_env == "PBP_PARTNER_EMAIL"
    assert (p.cfg.email, p.cfg.password, p.cfg.password_source) == ("partner@example.com", "pw-partner-1", "env")
    assert p.court.courts == ("Pickleball 1", "Pickleball 3") and p.court.players == 2
    assert (p.court.start, p.court.end) == (time(17), time(18)) and p.court.weekdays == {2}
    assert p.cfg.days_ahead == 4 and p.cfg.booking_time == "00:01"
    assert p.booking_url() == "https://app.playbypoint.com/book/lotus-racquet-center"
    assert "pw-partner-1" not in repr(cfg) + repr(p)
    # the default profile is untouched by the extra profile
    assert cfg.profile("default").cfg.email == "player@example.com"


def test_court_profile_plans_saturday_for_wednesday(multi):
    cfg = load_config(config_file=str(multi), need_secrets=False)
    sat = date(2026, 11, 28)
    plans = plan_profiles(cfg, sat)
    assert [(p.label, p.target.isoformat()) for p in plans] == [
        ("morning", "2026-11-30"), ("partner/partner", "2026-12-02")]
    assert plan_profiles(cfg, sat, only="partner")[0].target == date(2026, 12, 2)
    assert plan_profiles(cfg, date(2026, 11, 29), only="partner") == []
    assert 5 in run_weekdays(cfg)  # Saturday (already a run day for the default profile)
    runs = next_runs(cfg, datetime(2026, 11, 27, 12, 0, tzinfo=cfg.tz), 3)
    assert [(r.strftime("%a"), pl.label) for r, pl, _ in runs] == [
        ("Sat", "morning"), ("Sat", "partner/partner"), ("Sun", "morning")]


def test_plan_for_date_override(multi):
    cfg = load_config(config_file=str(multi), need_secrets=False)
    assert plan_for_date(cfg, date(2026, 12, 3), "partner").label == "partner/partner"  # any day
    assert plan_for_date(cfg, date(2026, 11, 16)).key == "morning"


def test_profiles_only_config_without_default(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(COURT)
    cfg = load_config(config_file=str(p), need_secrets=False)
    assert [x.name for x in cfg.profiles] == ["partner"]
    with pytest.raises(ConfigError, match="email or password"):
        load_config(config_file=str(p))  # no profile can sign in


def test_one_missing_login_does_not_block_the_other(monkeypatch, multi):
    monkeypatch.setenv("PBP_PASSWORD", "pw-default")
    cfg = load_config(config_file=str(multi))  # partner has no email yet: not fatal
    assert cfg.profile("default").has_credentials()
    assert not cfg.profile("partner").has_credentials()


def test_profiles_file_in_legacy_mode(monkeypatch, tmp_path):
    extra = tmp_path / "profiles.toml"
    extra.write_text(COURT)
    monkeypatch.setenv("PLAYBYPOINT_EMAIL", "a@b.c")
    monkeypatch.setenv("PLAYBYPOINT_PASSWORD", "x")
    monkeypatch.setenv("PBP_PROFILES_FILE", str(extra))
    cfg = load_config(str(tmp_path / "none.env"))
    assert cfg.legacy and [p.name for p in cfg.profiles] == ["default", "partner"]
    extra.write_text("[safety]\nmax_charge='1'\n")
    with pytest.raises(ConfigError, match="only contain"):
        load_config(str(tmp_path / "none.env"))


def test_custom_env_names_and_open_play_profile(monkeypatch, tmp_path):
    p = tmp_path / "config.toml"
    p.write_text('''
[[profiles]]
name = "kid"
kind = "open_play"
url = "https://app.playbypoint.com/programs/junior-play"
target_weekdays = ["Sat"]
player_name = "Kid Doe"
email_env = "KID_LOGIN"
password_env = "KID_SECRET"
''')
    monkeypatch.setenv("KID_LOGIN", "kid@example.com")
    monkeypatch.setenv("KID_SECRET", "k")
    cfg = load_config(config_file=str(p))
    k = cfg.profile("kid")
    assert k.cfg.player_name == "Kid Doe" and k.cfg.programs[0].key == "kid"
    plans = plan_profiles(cfg, date(2026, 11, 26))  # Thu + 2 = Sat
    assert [(x.label, x.program.url) for x in plans] == [("kid/kid", "https://app.playbypoint.com/programs/junior-play")]


@pytest.mark.parametrize("bad,match", [
    ('name = "default"', "profile name"),
    ('name = "Bad Name!"', "profile name"),
    ('kind = "lesson"', "kind must be"),
    ('end = "17:45"', "30-minute"),
    ('courts = []', "at least one court"),
    ('facility = "https://x"', "facility"),
    ('player_name = "x"', "not used by this kind"),
    ('typo_key = 1', "unknown key"),
    ('retry_seconds = 1', "retry_seconds"),
])
def test_profile_validation(tmp_path, bad, match):
    key = bad.split(" =")[0]
    body = "\n".join(ln for ln in COURT.splitlines() if not ln.startswith(key + " ")) + "\n" + bad + "\n"
    p = tmp_path / "config.toml"
    p.write_text(body)
    with pytest.raises(ConfigError, match=match):
        load_config(config_file=str(p), need_secrets=False)


def test_duplicate_profile_names(tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(COURT + COURT)
    with pytest.raises(ConfigError, match="duplicate"):
        load_config(config_file=str(p), need_secrets=False)


def test_scheduler_supports_several_booking_times(multi):
    from pbp_bot.scheduler.base import build_spec
    cfg = load_config(config_file=str(multi), need_secrets=False)
    spec = build_spec(cfg, "uv")
    assert 5 in spec.club_weekdays and spec.run_slots() == [(0, 1, [0, 1, 2, 3, 5, 6])]
    # Court profile at 07:00 (Lotus): a second trigger, only on its own run day (Sat).
    multi.write_text(multi.read_text() + 'booking_time = "07:00"\nretry_until = "07:10"\n')
    cfg = load_config(config_file=str(multi), need_secrets=False)
    spec = build_spec(cfg, "uv")
    assert spec.run_slots() == [(0, 1, [0, 1, 2, 3, 5, 6]), (7, 0, [5])]
    assert (spec.hour, spec.minute) == (0, 1) and spec.times_label() == "00:01, 07:00"


def test_bundled_court_example_loads(monkeypatch, tmp_path):
    from pbp_bot.config import EXAMPLES_DIR
    monkeypatch.setenv("PBP_PROFILES_FILE", str(EXAMPLES_DIR / "court-profile.toml"))
    cfg = load_config(config_file=None, need_secrets=False)
    p = cfg.profile("partner")
    assert p.court.facility == "lotus-racquet-center" and p.cfg.days_ahead == 4


def test_fallback_any_court_option(tmp_path):
    from pbp_bot.config import ConfigError, load_config
    p = tmp_path / "config.toml"
    p.write_text(COURT)
    assert load_config(config_file=str(p), need_secrets=False).profile("partner").court.fallback_any_court is False
    p.write_text(COURT + "fallback_any_court = true\n")
    assert load_config(config_file=str(p), need_secrets=False).profile("partner").court.fallback_any_court is True
    p.write_text(COURT + 'fallback_any_court = "yes"\n')
    with pytest.raises(ConfigError, match="fallback_any_court"):
        load_config(config_file=str(p), need_secrets=False)
