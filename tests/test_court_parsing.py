"""Pure court-page parsing (labels captured from the live Lotus booking page, Nov 29 2026)."""
from datetime import date, time
from decimal import Decimal

import pytest

from pbp_bot.court import parsing as P

WED = date(2026, 12, 2)
FIVE, SIX = time(17, 0), time(18, 0)


@pytest.mark.parametrize("label,start,end,wait", [
    ("5-5:30PM", 17 * 60, 17 * 60 + 30, False),
    ("5:30-6PM", 17 * 60 + 30, 18 * 60, False),
    ("7-7:30AM", 7 * 60, 7 * 60 + 30, False),
    ("11:30-12PM", 11 * 60 + 30, 12 * 60, False),   # AM start, noon end
    ("12-12:30PM", 12 * 60, 12 * 60 + 30, False),
    ("12:30-1PM", 12 * 60 + 30, 13 * 60, False),
    ("8:30-9AM +", 8 * 60 + 30, 9 * 60, True),       # waitlist
    ("6-6:30PM +", 18 * 60, 18 * 60 + 30, True),
    ("10:30-11PM", 22 * 60 + 30, 23 * 60, False),
    ("  5 - 5:30 pm ", 17 * 60, 17 * 60 + 30, False),
])
def test_parse_slot(label, start, end, wait):
    s = P.parse_slot(label)
    assert s and (s.start, s.end, s.waitlist) == (start, end, wait)


@pytest.mark.parametrize("label", ["PICKLEBALL", "NEXT", "WED 02", "13-14PM", "", "5-5:30"])
def test_parse_slot_rejects_non_slots(label):
    assert P.parse_slot(label) is None


def test_pick_slots_one_hour_needs_both_halves():
    labels = ["4:30-5PM", "5-5:30PM", "5:30-6PM", "6-6:30PM +"]
    assert P.pick_slots(labels, FIVE, SIX) == (["5-5:30PM", "5:30-6PM"], "")


def test_pick_slots_waitlist_is_never_clicked():
    assert P.pick_slots(["5-5:30PM", "5:30-6PM +"], FIVE, SIX) == (None, "waitlist")


def test_pick_slots_missing():
    assert P.pick_slots(["5-5:30PM"], FIVE, SIX) == (None, "missing")


def test_needed_slots_rejects_odd_lengths():
    with pytest.raises(ValueError):
        P.needed_slots(time(17, 0), time(17, 45))
    assert len(P.needed_slots(time(17, 0), time(18, 30))) == 3


def test_date_strip_matching():
    assert P.date_button_label(WED) == "WED 02"
    assert P.matches_date_button("WED 02", WED)
    assert P.matches_date_button("Wed\n2", WED)
    assert not P.matches_date_button("THU 03", WED)
    assert not P.matches_date_button("WED 09", WED)
    assert not P.matches_date_button("TUE 02", WED)


def test_time_selected_text():
    assert P.time_selected_text(FIVE, SIX) == "5:00 PM - 6:00 PM"
    assert P.has_time_selected("Select Detail ... Time Selected: 5:00 PM – 6:00 PM NEXT", FIVE, SIX)
    assert not P.has_time_selected("Time Selected: 5:00 PM - 5:30 PM", FIVE, SIX)


def test_pick_court_prefers_order_and_never_falls_back():
    listed = ["PICKLEBALL 2", "PICKLEBALL 3", "PICKLEBALL 4"]
    assert P.pick_court(listed, ["Pickleball 1", "Pickleball 3"]) == "PICKLEBALL 3"
    assert P.pick_court(listed + ["Pickleball 1"], ["Pickleball 1", "Pickleball 3"]) == "Pickleball 1"
    assert P.pick_court(["PICKLEBALL 2"], ["Pickleball 1", "Pickleball 3"]) is None
    assert P.looks_like_court("PICKLEBALL 12", "Pickleball")
    assert not P.looks_like_court("PICKLEBALL", "Pickleball")


def test_money_amounts_and_guard():
    text = ("Holder Total: $ 0.00 payment details Guest Total: $ 0.00 "
            "Name Price Tax Total Court $0.00 $0.00 $ 0.00")
    amounts = P.money_amounts(text)
    assert len(amounts) == 5
    assert P.amounts_within(amounts, Decimal("0"))[0]
    assert not P.amounts_within(P.money_amounts(text + " Fee $ 12.50"), Decimal("0"))[0]
    assert not P.amounts_within([], Decimal("0"))[0]
    assert not P.amounts_within(P.money_amounts("Refund -$5.00"), Decimal("0"))[0]
    assert P.amounts_within(P.money_amounts("$ 1,000.00"), Decimal("0"))[0] is False


def test_summary_time():
    assert P.summary_time_text(WED, FIVE, SIX) == "Wednesday, Dec 02, 5:00 PM - 6:00 PM"
    assert P.summary_matches("Details: Lotus Racquet Center, Pickleball Time: Wednesday, Dec 02, "
                             "5:00 PM - 6:00 PM Playing Time: 1 hour", WED, FIVE, SIX)
    assert not P.summary_matches("Time: Thursday, Dec 03, 5:00 PM - 6:00 PM", WED, FIVE, SIX)


def test_find_booking_on_bookings_and_details_pages():
    card = "Pickleball at Pickleball 1 Wednesday, Dec 02, 2026 05:00 PM - 06:00 PM Status Booked"
    assert P.find_booking(card, WED, FIVE, SIX, "Pickleball")
    assert not P.find_booking(card, date(2026, 12, 9), FIVE, SIX)
    assert not P.find_booking(card, WED, time(18, 0), time(19, 0))
    assert not P.find_booking(card.replace("Booked", "Cancelled"), WED, FIVE, SIX)
    assert not P.find_booking("nothing here", WED, FIVE, SIX)


def test_confirmation_number():
    assert P.confirmation_number("Booked Confirmation Number RESAABA34B098 Check in") == "RESAABA34B098"
    assert P.confirmation_number("no number") is None


def test_is_reddish():
    assert P.is_reddish("rgb(233, 84, 96)")
    assert P.is_reddish("rgba(220, 53, 69, 1)")
    assert not P.is_reddish("rgb(51, 51, 51)")
    assert not P.is_reddish("rgb(114, 150, 194)")   # selected blue
    assert not P.is_reddish("rgb(255, 255, 255)")
    assert not P.is_reddish("")


def test_odd_one_out_finds_the_selected_toggle():
    items = [("PICKLEBALL 1", "ui button|blue"), ("PICKLEBALL 3", "ui button|white"),
             ("PICKLEBALL 4", "ui button|white")]
    assert P.odd_one_out(items) == "PICKLEBALL 1"
    assert P.odd_one_out([("A", "x"), ("B", "y")]) is None          # ambiguous
    assert P.odd_one_out([("A", "x"), ("B", "x"), ("C", "x")]) is None  # none selected
    assert P.odd_one_out([("A", "x")]) is None


def test_court_selection_ok():
    four_before = [("PICKLEBALL 2", "sel"), ("PICKLEBALL 1", "n"), ("PICKLEBALL 3", "n"), ("PICKLEBALL 4", "n")]
    four_after = [("PICKLEBALL 2", "n"), ("PICKLEBALL 1", "sel"), ("PICKLEBALL 3", "n"), ("PICKLEBALL 4", "n")]
    assert P.court_selection_ok(four_before, four_after, "PICKLEBALL 1")
    assert not P.court_selection_ok(four_before, four_before, "PICKLEBALL 1")
    two_b = [("PICKLEBALL 1", "n"), ("PICKLEBALL 2", "sel")]
    two_a = [("PICKLEBALL 1", "sel"), ("PICKLEBALL 2", "n")]
    assert P.court_selection_ok(two_b, two_a, "PICKLEBALL 1")
    assert not P.court_selection_ok(two_b, two_b, "PICKLEBALL 1")
    assert P.court_selection_ok([("PICKLEBALL 3", "x")], [("PICKLEBALL 3", "x")], "Pickleball 3")


def test_checkout_court_mentions():
    text = "PICKLEBALL 2 PICKLEBALL 1 Time Selected ... Checkout Summary Details: Lotus, Pickleball 1 Total $0.00"
    assert P.courts_mentioned(P.checkout_section(text), "Pickleball") == {"pickleball 1"}
    assert P.courts_mentioned("Details: Lotus Racquet Center, Pickleball", "Pickleball") == set()


LIVE_MY_BOOKINGS = ("Hi, Jane Clubs Bookings Wallet Lotus Racquet Center Book Now $0.00 Club Credits My Bookings "
                    "View All Lotus Racquet Center RESERVATION Pickleball at Pickleball 1 Wednesday, December 2, "
                    "2026 05:00 PM - 06:00 PM PLAYERS F G PAYMENT Paid STATUS Booked Cancel Details Pros View All")


def test_find_booking_on_live_my_bookings_text():
    assert P.find_booking(LIVE_MY_BOOKINGS, WED, FIVE, SIX, "Pickleball")
    assert not P.find_booking(LIVE_MY_BOOKINGS, date(2026, 12, 20), FIVE, SIX)   # 'December 2' != 20
    assert not P.find_booking(LIVE_MY_BOOKINGS, date(2026, 12, 9), FIVE, SIX)
    assert not P.find_booking(LIVE_MY_BOOKINGS, WED, FIVE, SIX, "Tennis")


def test_find_booking_ignores_a_neighbouring_cards_date():
    two = ("RESERVATION Pickleball at Pickleball 1 Wednesday, December 2, 2026 05:00 PM - 06:00 PM STATUS Booked "
           "RESERVATION Pickleball at Pickleball 3 Wednesday, December 9, 2026 07:00 PM - 08:00 PM STATUS Booked")
    assert not P.find_booking(two, date(2026, 12, 9), FIVE, SIX)
    assert P.find_booking(two, date(2026, 12, 9), time(19), time(20))
    cancelled = two.replace("05:00 PM - 06:00 PM STATUS Booked", "05:00 PM - 06:00 PM STATUS Cancelled")
    assert not P.find_booking(cancelled, WED, FIVE, SIX)


def test_booking_countdown():
    live = "Select Time Booking for this day will open in: 06 h : 49 m : 58 s Select Detail"
    assert P.booking_countdown(live) == "06h49m58s"
    assert P.booking_countdown("BOOKING FOR THIS DAY WILL OPEN IN: 0 h : 5 m : 3 s") == "00h05m03s"
    assert P.booking_countdown("Booking for this day will open in:") == "countdown"
    assert P.booking_countdown("Select Time 5-5:30PM 5:30-6PM") is None


def test_pick_court_fallback_any_takes_lowest_other_court():
    prefs = ["Pickleball 1", "Pickleball 3"]
    # preferred courts still win, in preference order
    assert P.pick_court(["PICKLEBALL 6", "PICKLEBALL 3"], prefs, fallback_any=True) == "PICKLEBALL 3"
    assert P.pick_court(["PICKLEBALL 6", "PICKLEBALL 3", "Pickleball 1"], prefs, fallback_any=True) == "Pickleball 1"
    # none preferred: lowest-numbered other court
    assert P.pick_court(["PICKLEBALL 6", "PICKLEBALL 4"], prefs, fallback_any=True) == "PICKLEBALL 4"
    assert P.pick_court(["PICKLEBALL 6"], prefs, fallback_any=True) == "PICKLEBALL 6"
    # default (option off) keeps the old behaviour: nothing else is booked
    assert P.pick_court(["PICKLEBALL 6"], prefs) is None
    assert P.pick_court([], prefs, fallback_any=True) is None
