"""Court flow against an OFFLINE imitation of the booking widget (tests/fixtures/court_mock.html).

Runs real headless Chromium on a local file - never the real site. Skipped when the
Playwright browser is not installed. Login and the My Bookings check are stubbed.
"""
from datetime import date
from pathlib import Path

import pytest

from pbp_bot.config import load_config
from pbp_bot.court import flow as cf
from test_profiles import COURT

FIX = Path(__file__).parent / "fixtures"
WED = date(2026, 12, 2)


def _browser_ok() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(channel="chromium", headless=True, args=["--no-sandbox"]).close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(not _browser_ok(), reason="Playwright Chromium not installed")


@pytest.fixture
def prof(monkeypatch, tmp_path):
    p = tmp_path / "config.toml"
    p.write_text(COURT)
    monkeypatch.setenv("PBP_PARTNER_EMAIL", "partner@example.com")
    monkeypatch.setenv("PBP_PARTNER_PASSWORD", "pw")
    monkeypatch.setattr(cf, "login", lambda page, cfg, rec: None)
    monkeypatch.setattr(cf, "already_booked", lambda page, prof, target: False)
    monkeypatch.setattr(cf, "PAUSE_FACTOR", 0.15)
    pr = load_config(config_file=str(p)).profile("partner")
    pr.booking_url = lambda: (FIX / "court_mock.html").as_uri()
    return pr


def _run(prof, monkeypatch, *, dry_run=True, query="", page="court_mock.html"):
    seen = {}
    real_attempt_book = cf._book

    def spy_book(w, *a, **k):
        res = real_attempt_book(w, *a, **k)
        seen["booked"] = w.scope.evaluate("() => [window.booked, window.bookedCourt, window.smartAtBook]")
        return res
    monkeypatch.setattr(cf, "_book", spy_book)
    prof.booking_url = lambda: (FIX / page).as_uri() + query
    res = cf.attempt(prof, WED, dry_run=dry_run, capture=False, tag="t")
    return res, seen


def test_dry_run_reaches_checkout_and_stops_before_book(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch)
    assert res.status == "DRY_RUN_OK", res.detail
    assert "WOULD BOOK PICKLEBALL 1" in res.detail.upper() and "players=2 guests=1" in res.detail
    assert seen == {}  # _book never called


def test_dry_run_inside_an_iframe(prof, monkeypatch):
    res, _ = _run(prof, monkeypatch, page="court_iframe.html")
    assert res.status == "DRY_RUN_OK", res.detail


def test_book_on_mock_clicks_once_with_court_1_and_smart_off(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch, dry_run=False)
    assert res.status == "BOOKED", res.detail
    assert "confirmation=RESTEST123" in res.detail
    assert seen["booked"] == [True, "Pickleball 1", False]


def test_fallback_court_3(prof, monkeypatch):
    res, _ = _run(prof, monkeypatch, query="?courts=2,3,4")
    assert res.status == "DRY_RUN_OK" and "PICKLEBALL 3" in res.detail.upper(), res.detail


def test_no_preferred_court_books_nothing(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?courts=2,4,5")
    assert res.status == cf.NO_COURT and seen == {}


def test_paid_checkout_is_aborted(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?price=12.50")
    assert res.status == "ABORT_UNSAFE" and "12.50" in res.detail and seen == {}


def test_date_not_in_strip_is_not_open(prof, monkeypatch):
    monkeypatch.setattr(cf, "already_booked", lambda page, prof, target: False)
    prof.booking_url = lambda: (FIX / "court_mock.html").as_uri()
    res = cf.attempt(prof, date(2026, 12, 9), dry_run=True, capture=False, tag="t")
    assert res.status == "NOT_OPEN_YET" and "WED 09" in res.detail


def test_waitlist_slot_is_full(prof, monkeypatch):
    from datetime import time
    from dataclasses import replace
    prof.court = replace(prof.court, start=time(18, 0), end=time(19, 0))
    res, seen = _run(prof, monkeypatch, dry_run=False)
    assert res.status == "FULL" and seen == {}


def test_checkout_naming_another_court_aborts(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?namecourt&wrongcourt")
    assert res.status == "ABORT_UNSAFE" and "expected" in res.detail and seen == {}


def test_checkout_naming_our_court_passes(prof, monkeypatch):
    res, _ = _run(prof, monkeypatch, query="?namecourt")
    assert res.status == "DRY_RUN_OK", res.detail


def test_single_listed_court_keeps_auto_selection(prof, monkeypatch):
    res, _ = _run(prof, monkeypatch, query="?courts=3")
    assert res.status == "DRY_RUN_OK" and "PICKLEBALL 3" in res.detail.upper(), res.detail


def test_unreadable_smart_selection_aborts(prof, monkeypatch):
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?badsmart")
    assert res.status == "ABORT_UNSAFE" and "Next Available Court" in res.detail and seen == {}


def test_no_smart_option_is_fine(prof, monkeypatch):
    res, _ = _run(prof, monkeypatch, query="?nosmart")
    assert res.status == "DRY_RUN_OK", res.detail


def test_countdown_instead_of_slots_is_not_open_yet(prof, monkeypatch):
    """Day listed but locked until 7:00 AM ET: retryable NOT_OPEN_YET, nothing clicked/booked."""
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?countdown")
    assert res.status == "NOT_OPEN_YET", res.detail
    assert "06h49m58s" in res.detail and seen == {}


def test_fallback_any_court_books_other_court_when_preferred_missing(prof, monkeypatch):
    from dataclasses import replace
    prof.court = replace(prof.court, fallback_any_court=True)
    res, _ = _run(prof, monkeypatch, query="?courts=2,4,5")
    assert res.status == "DRY_RUN_OK" and "PICKLEBALL 2" in res.detail.upper(), res.detail


def test_fallback_any_court_keeps_preference_order(prof, monkeypatch):
    from dataclasses import replace
    prof.court = replace(prof.court, fallback_any_court=True)
    res, _ = _run(prof, monkeypatch, query="?courts=2,3,4")
    assert res.status == "DRY_RUN_OK" and "PICKLEBALL 3" in res.detail.upper(), res.detail


def test_fallback_any_court_paid_checkout_still_aborts(prof, monkeypatch):
    from dataclasses import replace
    prof.court = replace(prof.court, fallback_any_court=True)
    res, seen = _run(prof, monkeypatch, dry_run=False, query="?courts=6&price=12.50")
    assert res.status == "ABORT_UNSAFE" and seen == {}
