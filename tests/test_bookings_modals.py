"""Bookings-list reading and on-site dialog dismissal, against an OFFLINE mock page
(tests/fixtures/bookings_mock.html - never the real site). Browser tests are skipped when
Playwright Chromium is not installed; the pure parsing tests always run."""
from datetime import date
from pathlib import Path

import pytest

from pbp_bot import modals
from pbp_bot.config import load_config
from pbp_bot.court import flow as cf
from pbp_bot.court import parsing as P
from test_profiles import COURT

FIX = Path(__file__).parent / "fixtures"
WED2, WED9 = date(2026, 12, 2), date(2026, 12, 9)


# ------------------------------------------------------------------ pure parsing (no browser)
LIVE_ACCOUNT_PAGE = ("Hi, Felipe Clubs Bookings Wallet FG Profile Log out 10 Reservations ALL UNPAID PAID View history "
                     "RESERVATION Paid Lotus Racquet Center » Pickleball 1 Wed, Dec 09 05:00 PM - 06:00 PM Booked FG GP Details "
                     "RESERVATION Paid Lotus Racquet Center » Pickleball 3 Wed, Nov 04 05:00 PM - 06:00 PM Cancelled FG GP Details "
                     "Programs Pros Memberships Book")
LIVE_EMPTY_ACCOUNT_PAGE = ("Hi, Felipe Clubs Bookings Wallet FG Profile Log out Reservations ALL UNPAID PAID View history "
                           "Priority Requests View history Programs View history Programs Pros Memberships Book")
SIDEBAR_ONLY = "Hi, Felipe Clubs Bookings Wallet FG Profile Log out"


def test_ready_markers():
    assert P.bookings_page_ready(LIVE_EMPTY_ACCOUNT_PAGE)               # empty list is still readable
    assert P.bookings_page_ready("Club Credits My Bookings View All")
    assert P.bookings_page_ready("No upcoming bookings")
    assert not P.bookings_page_ready(SIDEBAR_ONLY)                      # sidebar 'Bookings' proves nothing
    assert not P.bookings_page_ready("")


def test_find_booking_on_account_page_text():
    from datetime import time
    five, six = time(17), time(18)
    assert P.find_booking(LIVE_ACCOUNT_PAGE, WED9, five, six, "Pickleball")
    assert not P.find_booking(LIVE_ACCOUNT_PAGE, date(2026, 12, 2), five, six, "Pickleball")
    assert not P.find_booking(LIVE_ACCOUNT_PAGE, date(2026, 11, 4), five, six, "Pickleball")   # cancelled
    assert not P.find_booking(LIVE_EMPTY_ACCOUNT_PAGE, WED9, five, six, "Pickleball")          # empty list


# ------------------------------------------------------------------ browser tests
def _browser_ok() -> bool:
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(channel="chromium", headless=True, args=["--no-sandbox"]).close()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(not _browser_ok(), reason="Playwright Chromium not installed")


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(channel="chromium", headless=True, args=["--no-sandbox"])
        pg = b.new_context().new_page()
        yield pg
        b.close()


@pytest.fixture
def prof(monkeypatch, tmp_path):
    f = tmp_path / "config.toml"
    f.write_text(COURT)
    monkeypatch.setenv("PBP_PARTNER_EMAIL", "partner@example.com")
    monkeypatch.setenv("PBP_PARTNER_PASSWORD", "pw")
    monkeypatch.setattr(cf, "PAUSE_FACTOR", 0.15)
    return load_config(config_file=str(f)).profile("partner")


def _use(prof, query: str):
    url = (FIX / "bookings_mock.html").as_uri() + query
    prof.bookings_url = lambda: url
    prof.bookings_urls = lambda: [url]


@needs_browser
@pytest.mark.parametrize("modal, how", [("later", "later"), ("xonly", "x"), ("esc", "esc")])
def test_dismiss_overlays_closes_the_dialog_without_clicking_start(page, modal, how):
    page.goto((FIX / "bookings_mock.html").as_uri() + f"?modal={modal}")
    assert modals.dismiss_overlays(page, wait_ms=3000) == 1
    assert page.locator("#dlg").count() == 0
    assert page.evaluate("[window.closedHow, window.started]") == [how, False]


@needs_browser
def test_dismiss_overlays_is_a_noop_without_a_dialog(page):
    page.goto((FIX / "bookings_mock.html").as_uri())
    assert modals.dismiss_overlays(page, wait_ms=1000) == 0
    assert page.evaluate("[window.closedHow, window.started]") == [None, False]


@needs_browser
def test_existing_booking_is_found_with_a_dialog_in_the_way(prof, page):
    _use(prof, "?modal=later&booking")
    assert cf.already_booked(page, prof, WED2) is True
    assert page.evaluate("window.started") is False


@needs_browser
def test_other_date_is_not_a_match(prof, page):
    _use(prof, "?booking")
    assert cf.already_booked(page, prof, date(2026, 12, 16)) is False


@needs_browser
def test_cancelled_booking_does_not_count(prof, page):
    _use(prof, "?booking&cancelled")
    assert cf.already_booked(page, prof, WED2) is False


@needs_browser
def test_reservations_heading_with_no_cards_is_a_valid_empty_list(prof, page):
    _use(prof, "?modal=later")          # the real Dec 5 situation: dialog + 'Reservations' headings only
    assert cf.already_booked(page, prof, WED9) is False


@needs_browser
def test_my_bookings_label_and_no_upcoming_bookings_text(prof, page):
    _use(prof, "?list=mybookings")
    assert cf.already_booked(page, prof, WED9) is False
    _use(prof, "?list=none&empty")
    assert cf.already_booked(page, prof, WED9) is False


@needs_browser
def test_bookings_heading_element_is_accepted(prof, page):
    _use(prof, "?list=bookings-h&booking")
    assert cf.already_booked(page, prof, WED2) is True


@needs_browser
def test_unreadable_page_still_refuses_to_book_blind(prof, page):
    _use(prof, "?list=none")            # only the sidebar's 'Bookings' button: no list at all
    with pytest.raises(cf.BookingsUnreadable):
        cf.already_booked(page, prof, WED9, timeout_ms=1500)


@needs_browser
def test_fallback_page_is_used_when_the_main_one_is_unreadable(prof, page):
    base = (FIX / "bookings_mock.html").as_uri()
    prof.bookings_url = lambda: base + "?list=none"
    prof.bookings_urls = lambda: [base + "?list=none", base + "?list=mybookings&booking"]
    assert cf.already_booked(page, prof, WED2, timeout_ms=1500) is True


def test_default_bookings_url_is_the_account_reservations_page(prof):
    assert prof.bookings_url().endswith("/account/reservations")
    assert prof.bookings_urls()[-1].endswith("/play")
