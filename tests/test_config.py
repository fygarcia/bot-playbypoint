from pbp_bot.config import load_config


def test_aliases_and_no_password_in_repr(monkeypatch, tmp_path):
    for k in ("PBP_EMAIL", "PBP_PASSWORD", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("PLAYBYPOINT_EMAIL", "a@b.c")
    monkeypatch.setenv("PLAYBYPOINT_PASSWORD", "s3cret-xyz")
    cfg = load_config(str(tmp_path / "none.env"))
    assert cfg.email == "a@b.c" and cfg.password == "s3cret-xyz"
    assert "s3cret-xyz" not in repr(cfg)
    monkeypatch.setenv("PBP_PASSWORD", "canon")
    assert load_config(str(tmp_path / "none.env")).password == "canon"
