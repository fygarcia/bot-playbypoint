"""Pure parsing helpers for the court booking page (no Playwright, fully unit-tested).

Everything here works on the *accessible names / visible text* captured from the live
Lotus Racquet Center booking page (walkthrough of Nov 29, 2026):

  date strip     buttons 'SUN 29', 'MON 30', 'TUE 01', 'WED 02'  (today .. today+4)
  time slots     30-minute buttons '5-5:30PM', '5:30-6PM', '11:30-12PM'; a trailing ' +'
                 ('8:30-9AM +', red outline) marks a WAITLIST slot - never clicked
  time selected  'Time Selected: 5:00 PM - 6:00 PM'
  courts         'PICKLEBALL 2' (CSS uppercase; the DOM may say 'Pickleball 2')
  checkout       'Time: Wednesday, Dec 02, 5:00 PM - 6:00 PM' and '$ 0.00' amounts
  countdown      'Booking for this day will open in: 06 h : 49 m : 58 s' (live check Nov 30,
                 2026: the new day is in the strip after midnight but its slots stay locked
                 until 7:00 AM Eastern; no time buttons are shown meanwhile)
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal

from ..guards import parse_money

DAY_ABBR = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]          # index == weekday()
DAY_FULL = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTH_ABBR = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

SLOT_MINUTES = 30  # the site sells courts in 30-minute buttons


def norm(text: str | None) -> str:
    """Collapse whitespace (incl. non-breaking spaces / newlines) to single spaces."""
    return " ".join((text or "").replace("\xa0", " ").split())


# --------------------------------------------------------------------------- date strip
def date_button_label(target: date) -> str:
    """The date-strip button for `target`, e.g. 'WED 02'. Built by hand: locale-proof."""
    return f"{DAY_ABBR[target.weekday()]} {target.day:02d}"


def matches_date_button(label: str, target: date) -> bool:
    """True when a date-strip button label ('WED 02', 'Wed\\n2') is the target day.

    Weekday + day-of-month is unambiguous because the strip only spans five days.
    """
    m = re.fullmatch(r"([A-Za-z]{3})\s*0?(\d{1,2})", norm(label))
    return bool(m) and m.group(1).upper() == DAY_ABBR[target.weekday()] and int(m.group(2)) == target.day


# --------------------------------------------------------------------------- time slots
@dataclass(frozen=True)
class Slot:
    """One 30-minute time button."""

    label: str        # accessible name exactly as on the page
    start: int        # minutes after midnight
    end: int          # minutes after midnight (1440 = midnight at the end of the day)
    waitlist: bool    # trailing '+': only a waitlist is offered -> never click


_SLOT = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*-\s*(\d{1,2})(?::(\d{2}))?\s*([AaPp])\.?[Mm]\.?\s*(\+)?$")


def _to_minutes(h: int, m: int, pm: bool) -> int:
    return (h % 12 + (12 if pm else 0)) * 60 + m


def parse_slot(label: str) -> Slot | None:
    """'5-5:30PM' -> Slot(start=17:00, end=17:30). None when it is not a time button.

    Only the END carries AM/PM ('11:30-12PM' = 11:30 AM to noon), so the start's half of
    the day is the one that makes the slot a sane positive length (<= 2 hours).
    """
    text = norm(label)
    m = _SLOT.match(text)
    if not m:
        return None
    sh, sm, eh, em = int(m.group(1)), int(m.group(2) or 0), int(m.group(3)), int(m.group(4) or 0)
    if not (1 <= sh <= 12 and 1 <= eh <= 12 and sm < 60 and em < 60):
        return None
    end = _to_minutes(eh, em, m.group(5).lower() == "p")
    if end == 0:
        end = 24 * 60  # '11:30-12AM' ends at midnight
    for start_pm in (m.group(5).lower() == "p", m.group(5).lower() != "p"):
        start = _to_minutes(sh, sm, start_pm)
        if 0 < end - start <= 120:
            return Slot(text, start, end, waitlist=bool(m.group(6)))
    return None


def minutes(t: time) -> int:
    return t.hour * 60 + t.minute


def needed_slots(start: time, end: time) -> list[tuple[int, int]]:
    """[(start, end), ...] 30-minute pieces covering start..end (e.g. 17:00-18:00 -> 2)."""
    a, b = minutes(start), minutes(end) or 24 * 60
    if b <= a or (b - a) % SLOT_MINUTES:
        raise ValueError(f"{start:%H:%M}-{end:%H:%M} is not a whole number of 30-minute slots")
    return [(m, m + SLOT_MINUTES) for m in range(a, b, SLOT_MINUTES)]


def pick_slots(labels: list[str], start: time, end: time) -> tuple[list[str] | None, str]:
    """Choose the buttons to click for start..end.

    Returns (labels in time order, "") on success, or (None, reason) where reason is
    "missing" (a needed slot is not listed) or "waitlist" (listed only as a waitlist '+').
    """
    slots = {}
    for lb in labels:
        s = parse_slot(lb)
        if s:
            # A real button wins over a waitlist twin with the same time, never the reverse.
            if (s.start, s.end) not in slots or slots[(s.start, s.end)].waitlist:
                slots[(s.start, s.end)] = s
    out = []
    for piece in needed_slots(start, end):
        s = slots.get(piece)
        if s is None:
            return None, "missing"
        if s.waitlist:
            return None, "waitlist"
        out.append(s.label)
    return out, ""


def fmt_12h(mins: int, pad_hour: bool = False) -> str:
    """1020 -> '5:00 PM' ('05:00 PM' with pad_hour)."""
    h, m = divmod(mins % (24 * 60), 60)
    h12 = h % 12 or 12
    return f"{h12:02d}:{m:02d} {'PM' if h >= 12 else 'AM'}" if pad_hour else f"{h12}:{m:02d} {'PM' if h >= 12 else 'AM'}"


def time_selected_text(start: time, end: time) -> str:
    """The confirmation the page prints once both slots are chosen: '5:00 PM - 6:00 PM'."""
    return f"{fmt_12h(minutes(start))} - {fmt_12h(minutes(end) or 24 * 60)}"


def has_time_selected(page_text: str, start: time, end: time) -> bool:
    """True when the page text says 'Time Selected: 5:00 PM - 6:00 PM' (dash-agnostic)."""
    t = re.sub(r"\s*[-–—]\s*", " - ", norm(page_text))
    return f"Time Selected: {time_selected_text(start, end)}".lower() in t.lower()


# --------------------------------------------------------------------------- courts
def court_key(name: str) -> str:
    """'PICKLEBALL  1' / 'Pickleball 1' -> 'pickleball 1' (CSS uppercase is cosmetic)."""
    return norm(name).lower()


def pick_court(available: list[str], preferences: list[str], fallback_any: bool = False) -> str | None:
    """First preferred court that is listed. Returns the page's own label, or None.

    Without `fallback_any` it never falls back to a court that is not in the preference
    list. With `fallback_any` (profile option fallback_any_court = true) and no preferred
    court listed, it returns another listed court: the lowest court number first.
    `available` only holds enabled (bookable) court buttons; the price guard at checkout
    still refuses anything above $0.00.
    """
    by_key = {court_key(a): a for a in available}
    for want in preferences:
        if court_key(want) in by_key:
            return by_key[court_key(want)]
    if fallback_any and available:
        def number(label: str) -> tuple[int, str]:
            m = re.search(r"(\d+)\s*$", court_key(label))
            return (int(m.group(1)) if m else 10**6, court_key(label))
        return sorted(available, key=number)[0]
    return None


def looks_like_court(label: str, sport: str) -> bool:
    """'PICKLEBALL 3' is a court button for sport 'Pickleball' ('Pickleball' alone is the type)."""
    return re.fullmatch(rf"{re.escape(sport.lower())}\s+\d+", court_key(label)) is not None


# --------------------------------------------------------------------------- checkout
_AMOUNT = re.compile(r"-?\s*\$\s*-?\s*\d[\d,]*(?:\.\d{1,2})?")


def money_amounts(text: str) -> list[str]:
    """Every '$ 0.00'-style amount in the checkout text, in page order.

    The guard requires ALL of them (per-player totals, price, tax, total columns) to be
    within the limit, so no single paid line can slip through. Negative / odd amounts
    are returned as-is and then fail parse_money (unsafe).
    """
    return [norm(m.group(0)) for m in _AMOUNT.finditer(norm(text))]


def amounts_within(amounts: list[str], max_charge: Decimal) -> tuple[bool, str]:
    """(ok, why). ok only when at least one amount exists and every one is <= max_charge."""
    if not amounts:
        return False, "no price found on checkout"
    for a in amounts:
        v = parse_money(a)
        if v is None or v > max_charge:
            return False, f"checkout amount {a!r} is above the guard ${max_charge:.2f} or unreadable"
    return True, f"all {len(amounts)} checkout amounts <= ${max_charge:.2f}"


def summary_time_text(target: date, start: time, end: time) -> str:
    """Checkout summary 'Time:' value, e.g. 'Wednesday, Dec 02, 5:00 PM - 6:00 PM'."""
    return (f"{DAY_FULL[target.weekday()]}, {MONTH_ABBR[target.month - 1]} {target.day:02d}, "
            f"{time_selected_text(start, end)}")


def summary_matches(text: str, target: date, start: time, end: time) -> bool:
    t = re.sub(r"\s*[-–—]\s*", " - ", norm(text)).lower()
    return summary_time_text(target, start, end).lower() in t


# --------------------------------------------------------------------------- bookings
MONTH_FULL = ["January", "February", "March", "April", "May", "June", "July", "August",
              "September", "October", "November", "December"]


def _date_regex(target: date) -> re.Pattern:
    """Ways a booking card / confirmation page prints the target date, e.g.
    'Wednesday, December 2, 2026' (My Bookings), 'Wednesday, Dec 02, 2026' (details page),
    '2026-12-02', '12/02/2026'. The day number must end there ('Dec 2' never matches 'Dec 20').
    """
    months = f"(?:{MONTH_FULL[target.month - 1]}|{MONTH_ABBR[target.month - 1]})\\.?"
    alts = [rf"{months}\s+0?{target.day}(?!\d)", re.escape(target.isoformat()),
            rf"0?{target.month}/0?{target.day}/(?:{target.year}|{target.year % 100})(?!\d)"]
    return re.compile("|".join(alts), re.I)


def _time_patterns(start: time, end: time) -> list[str]:
    a, b = minutes(start), minutes(end) or 24 * 60
    return [f"{fmt_12h(a, True)} - {fmt_12h(b, True)}", f"{fmt_12h(a)} - {fmt_12h(b)}"]


def find_booking(text: str, target: date, start: time, end: time, sport: str = "") -> bool:
    """True when the page text (bookings list / reservation details) shows a booking for
    target date + start..end that is not cancelled. An empty list simply returns False.

    /account/reservations card (Dec 2026): 'RESERVATION Paid Lotus Racquet Center » Pickleball 1
    Wed, Dec 02 05:00 PM - 06:00 PM Booked FG GP Details' (no year; other clubs' and lessons'
    cards are on the same page, hence the sport check; a wrong match errs on the safe side).

    Live card text (Nov 2026): 'RESERVATION Pickleball at Pickleball 1 Wednesday,
    December 2, 2026 05:00 PM - 06:00 PM PLAYERS F G PAYMENT Paid STATUS Booked'.
    The date must sit right BEFORE the time range (<= 60 chars) so a neighbouring card's
    date never counts; 'cancelled' is looked for only up to the next card.
    """
    t = re.sub(r"\s*[-–—]\s*", " - ", norm(text))
    low = t.lower()
    date_re = _date_regex(target)
    for pat in {p.lower() for p in _time_patterns(start, end)}:
        for m in re.finditer(re.escape(pat), low):
            i, j = m.start(), m.end()
            if not date_re.search(low[max(0, i - 60):i]):
                continue
            if sport and sport.lower() not in low[max(0, i - 160):i]:
                continue
            after = low[j:j + 160]
            cut = re.search(r"reservation|\b[a-z]+ at [a-z]+", after)  # start of the next card
            after = after[:cut.start()] if cut else after
            if "cancelled" in after or "canceled" in after:
                continue
            return True
    return False


# Markers that the bookings LIST itself is on screen (not just the site chrome). The sidebar
# link 'Bookings' is on every page, so that word alone proves nothing; the list heading does.
#   /account/reservations (Dec 2026): heading 'Reservations' (+ ALL / UNPAID / PAID tabs)
#   club home page iframe:            section 'My Bookings'
#   empty list (some pages):          'No upcoming bookings'
_BOOKINGS_HEADING = re.compile(
    r"\b(?:my\s+bookings|my\s+reservations|reservations|(?:no\s+)?upcoming\s+bookings|no\s+bookings)\b", re.I)


def bookings_page_ready(text: str) -> bool:
    """True when the page text shows the bookings list heading ('Reservations', 'My Bookings',
    'No upcoming bookings'). An empty list is still 'ready': it is a valid empty result."""
    return _BOOKINGS_HEADING.search(norm(text)) is not None


_CONFIRMATION = re.compile(r"Confirmation\s+Number\s*:?\s*([A-Z0-9-]{4,})", re.I)


def confirmation_number(text: str) -> str | None:
    """'Confirmation Number RESAABA34B098' -> 'RESAABA34B098'."""
    m = _CONFIRMATION.search(norm(text))
    return m.group(1) if m else None


_COUNTDOWN = re.compile(
    r"booking\s+for\s+this\s+day\s+will\s+open\s+in\s*:?\s*"
    r"(?:(\d+)\s*h\s*:?\s*)?(?:(\d+)\s*m\s*:?\s*)?(?:(\d+)\s*s)?", re.I)


def booking_countdown(text: str) -> str | None:
    """The 'not open yet' countdown shown instead of time buttons, or None.

    'Booking for this day will open in: 06 h : 49 m : 58 s' -> '06h49m58s'
    (just 'countdown' when the numbers cannot be read).
    """
    m = _COUNTDOWN.search(norm(text))
    if not m:
        return None
    h, mi, se = m.groups()
    if h is None and mi is None and se is None:
        return "countdown"
    return f"{int(h or 0):02d}h{int(mi or 0):02d}m{int(se or 0):02d}s"


# --------------------------------------------------------------------------- button state
_RGB = re.compile(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)")


def is_reddish(css_color: str | None) -> bool:
    """'rgb(230, 80, 90)' -> True. Waitlist time buttons are drawn with a red outline/text."""
    m = _RGB.search(css_color or "")
    if not m:
        return False
    r, g, b = (int(x) for x in m.groups())
    return r >= 170 and g <= 130 and b <= 140 and r - max(g, b) >= 60


def odd_one_out(items: list[tuple[str, str]]) -> str | None:
    """[(label, style signature), ...] -> the one label whose signature differs from all
    the others (which must share one signature). That is the SELECTED button in a group
    of toggle buttons. None when it cannot be told apart (then we refuse to book).
    """
    if len(items) == 1:
        return None  # a lone button gives no contrast; the caller decides
    counts: dict[str, int] = {}
    for _, sig in items:
        counts[sig] = counts.get(sig, 0) + 1
    if len(counts) != 2:
        return None
    odd = [sig for sig, n in counts.items() if n == 1]
    if len(odd) != 1 or (len(items) == 2):
        # with two buttons both signatures occur once: ambiguous
        return None
    return next(label for label, sig in items if sig == odd[0])


def court_selection_ok(before: list[tuple[str, str]], after: list[tuple[str, str]], chosen: str) -> bool:
    """Is `chosen` the selected court after our click?

    * one court listed: it is the only one that can be booked -> ok;
    * three or more: it must be the odd one out;
    * exactly two: its style must have swapped with the other button's.
    """
    if len(after) == 1:
        return court_key(after[0][0]) == court_key(chosen)
    if len(after) >= 3:
        sel = odd_one_out(after)
        return sel is not None and court_key(sel) == court_key(chosen)
    b, a = dict(before), dict(after)
    other = next((lb for lb in a if court_key(lb) != court_key(chosen)), None)
    if other is None or chosen not in a or chosen not in b or other not in b:
        return False
    return a[chosen] != a[other] and a[chosen] == b[other] and a[other] == b[chosen]


def checkout_section(text: str) -> str:
    """The checkout part of the widget text: everything after the last 'Summary' heading
    (earlier steps, e.g. the court buttons, sit above it)."""
    t = norm(text)
    i = t.lower().rfind("summary")
    return t[i:] if i >= 0 else t


def courts_mentioned(text: str, sport: str) -> set[str]:
    """{'pickleball 1', ...} named in a text, e.g. 'Details: ..., Pickleball 1'."""
    return {f"{sport.lower()} {n}" for n in re.findall(rf"\b{re.escape(sport)}\s+(\d+)\b", norm(text), re.I)}
