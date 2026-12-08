"""Court reservation browser flow (headless Playwright/Chromium). One `attempt()` = one pass:

  login -> (close on-site dialogs) -> bookings-list check (idempotency)
  -> /book/<facility>  step 1: date strip -> type (Pickleball) -> 30-min slots -> court
  -> NEXT  step 2: number of players -> ADD PLAYERS -> Guest Player -> rename -> Save
  -> NEXT  step 3: checkout: uncheck 'Smart Selection | Next Available Court',
           verify summary + every $ amount (price guard) -> BOOK (the single booking click)

Built from a live walkthrough of the Lotus Racquet Center page (Nov 29, 2026; nothing
booked). The page is a React app; elements are found by their visible text (CSS
uppercase is ignored) and may live inside an iframe, so every lookup goes through
the frame that holds the booking widget.

Safety (mirrors the open-play flow):
  * BOOK is clicked once, only after every check passed and only when not dry-run;
    the page is flagged BEFORE the click so any later error is never retried;
  * waitlist slots ('+') are never clicked; only the configured courts are booked
    (unless the profile sets fallback_any_court = true: then any other listed court);
  * any amount above the price guard ($0.00 by default) aborts with ABORT_UNSAFE.
"""
from __future__ import annotations

import logging
import re
from datetime import date

from playwright.sync_api import Page, sync_playwright

from ..flow import (ALREADY, BOOKED, DRY_RUN_OK, ERROR, FULL, NOT_OPEN, UNSAFE, UNVERIFIED,
                    LoginFailed, Recorder, Result, _launch, login)
from ..modals import dismiss_overlays
from . import parsing as P

log = logging.getLogger("pbp")

NO_COURT = "NO_COURT"          # none of the preferred courts is offered for the slot
WIDGET_TEXT = "Select date and time"
TYPES = {"clay", "hard", "pickleball"}  # 'Select Type' toggles seen at Lotus
PAUSE_FACTOR = 1.0  # scales every fixed pause (tests on the offline mock page use less)


def _pause(page: Page, ms: int) -> None:
    page.wait_for_timeout(int(ms * PAUSE_FACTOR))

# JS: list every visible button-like element with its text (incl. ::before/::after
# content, e.g. the waitlist ' +'), state and a style signature; tag each one with
# data-pbp-btn=<index> so Python can click exactly the element it inspected.
_BUTTONS = r"""() => {
  const sel = 'button, [role="button"], a.button, .ui.button, input[type=button], input[type=submit]';
  const out = [];
  document.querySelectorAll(sel).forEach((el, i) => {
    const r = el.getClientRects();
    if (!(el.offsetWidth || el.offsetHeight || r.length)) return;
    if (el.closest('footer, nav, header')) return;   // site menu links ('Book', ...) are not widget buttons
    const pseudo = (p) => {
      const c = getComputedStyle(el, p).content;
      return (c && c !== 'none' && c !== 'normal') ? c.replace(/^["']|["']$/g, '') : '';
    };
    const raw = el.tagName === 'INPUT' ? (el.value || '') : (el.textContent || '');
    const cs = getComputedStyle(el);
    const cls = typeof el.className === 'string' ? el.className : '';
    el.setAttribute('data-pbp-btn', String(i));
    out.push({i, cls,
      text: (pseudo('::before') + ' ' + raw + ' ' + pseudo('::after')).replace(/\s+/g, ' ').trim(),
      aria: el.getAttribute('aria-label') || '',
      disabled: !!el.disabled || el.getAttribute('aria-disabled') === 'true' || /\bdisabled\b/.test(cls),
      color: cs.color, border: cs.borderTopColor,
      sig: cls.replace(/\bpbp-\S+/g, '') + '|' + cs.backgroundColor + '|' + cs.color});
  });
  return out;
}"""

# JS: the 'Smart Selection | Next Available Court' checkbox: report its state and tag
# the element to click (label/container). Returns null when it is not on the page.
_SMART = r"""() => {
  const all = Array.from(document.querySelectorAll('label, span, div, p'));
  const lab = all.find(e => /next available court/i.test(e.textContent || '') &&
                            (e.textContent || '').length < 120 && !e.querySelector('label, div'));
  if (!lab) return null;
  let box = lab, input = null;
  for (let k = 0; k < 4 && box; k++, box = box.parentElement) {
    input = box.querySelector('input[type=checkbox]');
    if (input || /checkbox/.test(box.className || '')) break;
  }
  const host = box || lab.parentElement;
  lab.setAttribute('data-pbp-smart', '1');                 // first try: click the label text
  if (input) input.setAttribute('data-pbp-smart-input', '1'); // fallback: the box itself
  let checked = null;
  if (input) checked = !!input.checked;
  else if (host.getAttribute('aria-checked')) checked = host.getAttribute('aria-checked') === 'true';
  else if (/\bchecked\b/.test(host.className || '')) checked = true;
  else if (/checkbox/.test(host.className || '')) checked = false;
  return {checked, text: (lab.textContent || '').trim()};
}"""

# JS: in the open 'Select a Players' modal, tag the 'Add' button of the 'Guest Player' row.
_GUEST_ADD = r"""() => {
  const rows = Array.from(document.querySelectorAll('*')).filter(e => e.children.length === 0 &&
      (e.textContent || '').trim() === 'Guest Player' && e.getClientRects().length);
  for (const r of rows) {
    let box = r;
    for (let k = 0; k < 6 && box; k++, box = box.parentElement) {
      const btn = Array.from(box.querySelectorAll('button, [role="button"], .ui.button'))
                  .find(b => (b.textContent || '').trim().toLowerCase() === 'add');
      if (btn) { btn.setAttribute('data-pbp-guest-add', '1'); return true; }
    }
  }
  return false;
}"""

# JS: the pencil (edit) icon on the player row that still reads 'Guest Player (Guest)'.
# The icon has no accessible name: take an element whose class looks like an edit/pencil
# icon, else the first empty clickable that is not the trash/delete button.
_GUEST_PENCIL = r"""() => {
  const leaves = Array.from(document.querySelectorAll('*')).filter(e => e.children.length === 0 &&
      (e.textContent || '').trim() === 'Guest Player' && e.getClientRects().length);
  const bad = /trash|delete|remove|danger|red/i;
  for (const leaf of leaves) {
    let row = leaf;
    for (let k = 0; k < 5 && row; k++, row = row.parentElement) {
      if ((row.textContent || '').length > 200) break;   // climbed past the player row
      if (!/\(Guest\)/.test(row.textContent || '')) continue;
      const cands = Array.from(row.querySelectorAll('i, svg, button, [role="button"], span, a'))
        .filter(e => !(e.textContent || '').trim() && (e.offsetWidth || e.getBoundingClientRect().width) && !bad.test((e.getAttribute('class') || '') +
                     ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.parentElement?.getAttribute('class') || '')));
      const pick = cands.find(e => /pencil|edit|pen\b/i.test(e.getAttribute('class') || '')) || cands[0];
      if (pick) { pick.setAttribute('data-pbp-pencil', '1'); return pick.getAttribute('class') || pick.tagName; }
    }
  }
  return null;
}"""


class Widget:
    """The booking widget: a Page or the Frame that holds it, plus small helpers."""

    def __init__(self, page: Page, rec: Recorder):
        self.page, self.rec = page, rec
        self.scope = page

    def locate(self, timeout_ms: int = 45_000) -> None:
        """Find the frame showing 'Select date and time' (top page or an iframe)."""
        waited = 0
        while waited <= timeout_ms:
            for fr in [self.page.main_frame, *self.page.frames]:
                try:
                    if fr.get_by_text(WIDGET_TEXT, exact=False).count():
                        self.scope = fr
                        return
                except Exception:  # a frame detached while we looked
                    continue
            _pause(self.page, 1000)
            waited += 1000
        raise RuntimeError(f"booking widget ('{WIDGET_TEXT}') not found")

    def text(self) -> str:
        return P.norm(self.scope.locator("body").inner_text())

    def buttons(self) -> list[dict]:
        return self.scope.evaluate(_BUTTONS)

    def click_btn(self, b: dict, pause_ms: int = 900) -> None:
        self.scope.locator(f"[data-pbp-btn='{b['i']}']").first.click()
        _pause(self.page, pause_ms)

    def find(self, pred) -> list[dict]:
        return [b for b in self.buttons() if pred(b)]

    def wait_for(self, pred, what: str, timeout_ms: int = 15_000, stop=None) -> list[dict]:
        """Wait until some button matches `pred` and return the matches.

        `stop` (optional, no-arg callable): when it returns True while nothing matches,
        stop waiting and return [] (e.g. the page shows a 'not open yet' countdown).
        """
        waited = 0
        while True:
            found = self.find(pred)
            if not found and stop is not None and stop():
                return []
            if found or waited >= timeout_ms:
                if not found:
                    raise RuntimeError(f"{what} not found on the booking page")
                return found
            _pause(self.page, 500)
            waited += 500


def _countdown_stop(w: Widget):
    """A wait_for `stop` callback: True once the page shows the 'will open in' countdown."""
    return lambda: P.booking_countdown(w.text()) is not None


def _countdown_detail(w: Widget, target: date) -> str:
    left = P.booking_countdown(w.text()) or "countdown"
    return f"{P.date_button_label(target)} listed but booking not open yet (opens in {left})"


def _name(b: dict) -> str:
    return P.norm(b["text"] or b["aria"])


def _is_next(b: dict) -> bool:
    return re.match(r"^next\b", _name(b), re.I) is not None


class BookingsUnreadable(RuntimeError):
    """The bookings list could not be read: we do not book blind (retried as ERROR)."""


def _frames_text(page: Page) -> str:
    parts = []
    for fr in page.frames:
        try:
            if not fr.is_detached():
                parts.append(P.norm(fr.locator("body").inner_text(timeout=5000)))
        except Exception:
            continue
    return " ".join(parts)


_HEADING = re.compile(r"^\s*(my\s+)?bookings\s*$", re.I)


def _has_bookings_heading(page: Page) -> bool:
    """A real HEADING element reading 'Bookings' / 'My Bookings' (the sidebar link with the
    same label is a button/link, so it does not count)."""
    for fr in page.frames:
        try:
            if fr.is_detached():
                continue
            for h in fr.get_by_role("heading").all():
                if _HEADING.match(h.inner_text(timeout=2000) or ""):
                    return True
        except Exception:
            continue
    return False


def _primary_ready(page: Page, text: str) -> bool:
    """/account/reservations is rendered: list heading text ('Reservations', 'My Bookings',
    'No upcoming bookings') or a 'Bookings' heading element."""
    return P.bookings_page_ready(text) or _has_bookings_heading(page)


def _club_home_ready(page: Page, text: str) -> bool:
    """Club home page: only the 'My Bookings' section counts (it is absent when empty)."""
    return "my bookings" in text.lower()


def _read_bookings_page(page: Page, url: str, ready, timeout_ms: int) -> str | None:
    """Open `url` and return the page text once the bookings list has rendered and settled,
    or None when the list heading (`ready(page, text)`) never shows up.

    The list can render a moment after its heading, and an empty list is just a heading, so
    "no booking found" is only trusted after the text stayed identical across two reads
    1.5 s apart. Late pop-ups are closed while we wait (they would not change the text
    but would block any later click).
    """
    page.goto(url, wait_until="domcontentloaded")
    dismiss_overlays(page, wait_ms=1500)
    waited, text = 0, ""
    while waited <= timeout_ms:
        text = _frames_text(page)
        if ready(page, text):
            break
        dismiss_overlays(page, wait_ms=0)
        _pause(page, 1000)
        waited += 1000
    else:
        return None
    stable = 0
    for _ in range(8):
        _pause(page, 1500)
        dismiss_overlays(page, wait_ms=0)
        now = _frames_text(page)
        stable = stable + 1 if now == text else 0
        text = now
        if stable >= 2:
            break
    return text


def already_booked(page: Page, prof, target: date, timeout_ms: int = 25_000) -> bool:
    """Idempotency: does the account's bookings list already show this date + time?

    Pages (prof.bookings_urls()), verified live with Felipe's account (Dec 5 2026):
      * https://app.playbypoint.com/account/reservations - what the sidebar 'Bookings' button
        opens. Cards: 'RESERVATION Paid Lotus Racquet Center » Pickleball 1 Wed, Dec 02
        05:00 PM - 06:00 PM Booked'. With nothing booked it is just the headings
        'Reservations ALL UNPAID PAID View history ...' - a VALID EMPTY LIST.
      * https://app.playbypoint.com/play - club home iframe with a 'My Bookings' section
        (absent when empty, so there it only counts when the section is present). Fallback.
    The first page that renders its list decides. If none does, raise BookingsUnreadable:
    never book blind, a second booking for the same slot could cost money.
    """
    c = prof.court
    main = prof.bookings_url()
    for url in prof.bookings_urls():
        ready = _primary_ready if url == main else _club_home_ready
        text = _read_bookings_page(page, url, ready, timeout_ms)
        if text is None:
            log.warning("bookings list not shown on %s", url.split("?")[0])
            continue
        found = P.find_booking(text, target, c.start, c.end, c.sport)
        log.info("bookings check %s: %s", url.split("?")[0], "booking found" if found else "no booking for target")
        return found
    raise BookingsUnreadable(f"bookings list not found on {main.split('?')[0]} - not booking blind")


# --------------------------------------------------------------------------- step 1
def select_date_time_court(w: Widget, prof, target: date) -> tuple[str | None, str, str]:
    """Pick date, type, slots and court. Returns (outcome code or None, detail, court)."""
    c = prof.court
    # Date strip: the target day is only listed once it is bookable (today .. today+4).
    dates = w.wait_for(lambda b: P.parse_slot(_name(b)) is None and re.fullmatch(
        r"[A-Za-z]{3}\s*\d{1,2}", _name(b)) is not None, "date strip")
    hit = [b for b in dates if P.matches_date_button(_name(b), target)]
    if not hit or hit[0]["disabled"]:
        shown = ", ".join(_name(b) for b in dates)
        return NOT_OPEN, f"{P.date_button_label(target)} not in date strip yet ({shown})", ""
    w.click_btn(hit[0])
    w.rec.step(w.page, "date-selected")

    # Type toggle ('Clay' / 'Hard' / 'Pickleball'): courts only show after choosing it.
    typ = w.wait_for(lambda b: _name(b).lower() == c.sport.lower(), f"type button {c.sport!r}",
                     stop=_countdown_stop(w))
    if not typ:  # the day is listed but still locked (countdown instead of the widget)
        return NOT_OPEN, _countdown_detail(w, target), ""
    types = [(_name(b), b["sig"]) for b in w.buttons() if _name(b).lower() in TYPES | {c.sport.lower()}]
    sel = P.odd_one_out(types)
    if not (sel and sel.lower() == c.sport.lower()):  # a second click could toggle it off
        w.click_btn(typ[0])
    w.rec.step(w.page, "type-selected")

    # Time slots: 30-min buttons. Waitlist buttons ('+' or red outline) never count.
    # A day that is listed but not bookable yet shows a countdown instead of any slot
    # ('Booking for this day will open in: 06 h : 49 m : 58 s', 7:00 AM ET at Lotus):
    # that is "not open yet" (retryable), never NO_COURT or an error.
    slot_btns = w.wait_for(lambda b: P.parse_slot(_name(b)) is not None, "time slots",
                           stop=_countdown_stop(w))
    if not slot_btns:
        return NOT_OPEN, _countdown_detail(w, target), ""
    labels = []
    for b in slot_btns:
        s = P.parse_slot(_name(b))
        red = P.is_reddish(b["color"]) or P.is_reddish(b["border"]) or "waitlist" in b["cls"].lower()
        labels.append(_name(b) + (" +" if (red or b["disabled"]) and not s.waitlist else ""))
    picked, why = P.pick_slots(labels, c.start, c.end)
    want = P.time_selected_text(c.start, c.end)
    if picked is None:
        code = FULL if why == "waitlist" else NOT_OPEN
        return code, f"slot {want} {why} on {target.isoformat()}", ""
    for lb in picked:  # click in time order; labels may carry our ' +' marker -> strip
        btn = next(b for b in w.buttons() if P.parse_slot(_name(b)) and _name(b) == lb.removesuffix(" +"))
        w.click_btn(btn)
    if not P.has_time_selected(w.text(), c.start, c.end):
        return UNSAFE, f"page does not confirm 'Time Selected: {want}' after clicking {picked}", ""
    w.rec.step(w.page, "time-selected")

    # Court: only a court from the preference list, unless the profile opts in to
    # fallback_any_court (then any other listed, enabled court is a backup).
    def courts():
        return [b for b in w.buttons() if P.looks_like_court(_name(b), c.sport) and not b["disabled"]]
    before = courts()
    names = [_name(b) for b in before]
    chosen = P.pick_court(names, list(c.courts), fallback_any=c.fallback_any_court)
    if chosen is not None and P.court_key(chosen) not in {P.court_key(x) for x in c.courts}:
        log.info("fallback court: none of %s listed, using %s (fallback_any_court)",
                 ", ".join(c.courts), chosen)
    if chosen is None:
        return NO_COURT, f"none of {', '.join(c.courts)} offered for {want} (listed: {', '.join(names) or 'none'})", ""
    pre = [(_name(b), b["sig"]) for b in before]
    if len(before) == 1:
        # One court listed: the page auto-selects a court (live walkthrough), so it is ours.
        # Do not click it (a second click could toggle it off); NEXT must be enabled below.
        log.info("only %s is listed: keeping the page's auto-selection", chosen)
    elif P.odd_one_out(pre) is None or P.court_key(P.odd_one_out(pre)) != P.court_key(chosen):
        w.click_btn(next(b for b in before if _name(b) == chosen))  # clicking a selected one could toggle it off
    after = [(_name(b), b["sig"]) for b in courts()]
    if not P.court_selection_ok(pre, after, chosen):
        return UNSAFE, f"could not verify that {chosen} is the selected court", chosen
    if not P.has_time_selected(w.text(), c.start, c.end):
        return UNSAFE, f"time selection changed after choosing {chosen}", chosen
    w.rec.step(w.page, "court-selected")
    nxt = w.wait_for(_is_next, "NEXT button")[-1]
    if nxt["disabled"]:
        return UNSAFE, "NEXT disabled after date/time/court", chosen
    w.click_btn(nxt, 1500)
    return None, "", chosen


# --------------------------------------------------------------------------- step 2
def select_players(w: Widget, prof) -> str | None:
    """Set the number of players and add/rename each guest. Returns an error text or None."""
    c = prof.court
    n = w.wait_for(lambda b: _name(b) == str(c.players), f"number-of-players button {c.players}")
    w.click_btn(n[0])
    w.rec.step(w.page, "players-count")
    for guest in c.guests:
        add = w.wait_for(lambda b: re.fullmatch(r"\+?\s*add players", _name(b), re.I) is not None,
                         "ADD PLAYERS")
        w.click_btn(add[0], 1200)
        w.scope.get_by_text("Guest Users", exact=False).first.wait_for(timeout=15_000)
        if not w.scope.evaluate(_GUEST_ADD):
            return "'Guest Player' Add button not found in the players modal"
        w.scope.locator("[data-pbp-guest-add='1']").first.click()
        _pause(w.page, 1200)
        w.rec.step(w.page, "guest-added")
        icon = w.scope.evaluate(_GUEST_PENCIL)
        if not icon:
            return "edit (pencil) icon for 'Guest Player' not found"
        log.info("guest row edit icon: %s", icon)
        w.scope.locator("[data-pbp-pencil='1']").first.click()
        _pause(w.page, 800)
        box = w.scope.locator("input")
        target_input = None
        for i in range(box.count()):
            if (box.nth(i).input_value() or "").strip() == "Guest Player":
                target_input = box.nth(i)
                break
        if target_input is None:
            return "guest name input (value 'Guest Player') not found"
        target_input.fill(guest)
        save = w.wait_for(lambda b: _name(b).lower() == "save", "Save button")
        w.click_btn(save[0], 1200)
        if not re.search(rf"{re.escape(guest)}\s*\(Guest\)", w.text(), re.I):
            return f"guest row does not read '{guest} (Guest)' after saving"
        w.rec.step(w.page, "guest-named")
    text = w.text()
    if re.search(r"please fill in", text, re.I):
        return "page still says 'Please fill in ...' after adding players"
    # The current step's NEXT is the last one on the page (earlier steps sit above it).
    nxt = w.wait_for(_is_next, "NEXT button")[-1]
    if nxt["disabled"]:
        return "NEXT disabled after players selection"
    w.click_btn(nxt, 1500)
    return None


# --------------------------------------------------------------------------- step 3
def prepare_checkout(w: Widget, prof, target: date, court: str) -> tuple[bool, str, str | None]:
    """Uncheck Smart Selection and run every pre-BOOK check. Returns (ok, why, total).

    The live checkout summary (Nov 2026) names only 'Lotus Racquet Center, Pickleball',
    not the court number; the court is pinned by the verified step-1 selection plus
    Smart Selection OFF. If the summary ever names a court, it must be ours.
    """
    c, cfg = prof.court, prof.cfg
    w.scope.get_by_text("Playing Time", exact=False).first.wait_for(timeout=20_000)
    _pause(w.page, 800)
    smart = w.scope.evaluate(_SMART)
    if smart is None and "next available court" in w.text().lower():
        # The option is on the page but its checkbox was not recognised: fail closed.
        return False, "'Next Available Court' shown but its checkbox state is unreadable", None
    if smart is None:
        log.info("no 'Next Available Court' option on checkout")
    else:
        for sel in ("[data-pbp-smart='1']", "[data-pbp-smart-input='1']"):
            if smart is None or smart["checked"] is False:
                break
            loc = w.scope.locator(sel)
            if loc.count():
                loc.first.click(force=True)  # the real input may be visually hidden (Semantic UI)
                _pause(w.page, 1000)
            smart = w.scope.evaluate(_SMART)
        if smart is None or smart["checked"] is not False:
            return False, "could not confirm 'Smart Selection | Next Available Court' is unchecked", None
    w.rec.step(w.page, "checkout")
    text = w.text()
    if not P.summary_matches(text, target, c.start, c.end):
        return False, f"checkout summary does not say '{P.summary_time_text(target, c.start, c.end)}'", None
    if c.sport.lower() not in text.lower():
        return False, f"checkout summary does not mention {c.sport}", None
    named = P.courts_mentioned(P.checkout_section(text), c.sport)
    if named and named != {P.court_key(court)}:
        return False, f"checkout names {', '.join(sorted(named))}, expected {court}", None
    log.info("checkout court check: %s", f"summary names {court}" if named else "summary names no court number")
    for g in c.guests:
        if g.lower() not in text.lower():
            return False, f"guest {g!r} missing on checkout", None
    amounts = P.money_amounts(text)
    ok, why = P.amounts_within(amounts, cfg.max_charge)
    total = amounts[-1] if amounts else None
    log.info("checkout amounts=%r -> %s", amounts, why)
    if ok and _book_button(w) is None:  # checked in dry-run too, so the lookup is proven
        return False, "expected exactly one enabled BOOK button on checkout", total
    return ok, why, total


def _book_button(w: Widget) -> dict | None:
    book = w.find(lambda b: _name(b).lower() == "book")
    return book[0] if len(book) == 1 and not book[0]["disabled"] else None


def _book(w: Widget, prof, target: date, court: str, total: str | None) -> Result:
    c = prof.court
    btn = _book_button(w)
    if btn is None:
        return Result(UNSAFE, "expected exactly one enabled BOOK button", total)
    book = [btn]
    w.page._pbp_confirm_clicked = True  # set BEFORE clicking: any later failure is non-retryable
    w.click_btn(book[0], 6000)  # <-- the only real court-booking action in the codebase
    w.rec.step(w.page, "after-book")
    try:
        w.page.wait_for_url(re.compile(r"/reservations/\d+"), timeout=20_000)
    except Exception:
        pass
    text = " ".join(P.norm(fr.locator("body").inner_text()) for fr in w.page.frames if not fr.is_detached())
    conf = P.confirmation_number(text)
    # The checkout itself already shows the date/time, so a time match alone proves
    # nothing: require a confirmation number, or the reservation page plus the time.
    on_page = bool(re.search(r"/reservations/\d+", w.page.url)) and P.find_booking(text, target, c.start, c.end)
    if conf or on_page:
        same_court = P.court_key(court) in text.lower()
        note = "" if same_court else f" - WARNING: {court} not shown on the confirmation"
        return Result(BOOKED, f"{court} {target.isoformat()} {P.time_selected_text(c.start, c.end)} "
                              f"confirmation={conf or '?'} url={w.page.url.split('?')[0]}{note}", total)
    return Result(UNVERIFIED, "clicked BOOK but no confirmation seen - check My Bookings manually", total)


def attempt(prof, target: date, *, dry_run: bool, capture: bool, tag: str) -> Result:
    """One full pass for a court profile (signature mirrors flow.attempt)."""
    cfg, c = prof.cfg, prof.court
    rec = Recorder(cfg, capture, tag)
    with sync_playwright() as p:
        browser, ctx = _launch(p, cfg)
        page = ctx.new_page()
        page.set_default_timeout(30_000)
        res = Result(ERROR, "not started")
        try:
            login(page, cfg, rec)
            dismiss_overlays(page, wait_ms=3000)  # first-visit dialog shows ~1 s after login
            booked = already_booked(page, prof, target)
            rec.step(page, "bookings")
            if booked:
                res = Result(ALREADY, f"bookings page shows {target.isoformat()} "
                                      f"{P.time_selected_text(c.start, c.end)}")
            else:
                page.goto(prof.booking_url(), wait_until="domcontentloaded")
                dismiss_overlays(page, wait_ms=1500)
                w = Widget(page, rec)
                w.locate()
                rec.step(page, "booking-page")
                code, detail, court = select_date_time_court(w, prof, target)
                if code:
                    res = Result(code, detail)
                else:
                    err = select_players(w, prof)
                    if err:
                        res = Result(ERROR, err)  # nothing booked yet: safe to retry
                    else:
                        ok, why, total = prepare_checkout(w, prof, target, court)
                        what = (f"{court} {target:%a %Y-%m-%d} {P.time_selected_text(c.start, c.end)} "
                                f"players={c.players} guests={len(c.guests)}")
                        if not ok:
                            res = Result(UNSAFE, why, total)
                        elif dry_run:
                            res = Result(DRY_RUN_OK, f"stopped before BOOK: would book {what} ({why})", total)
                        else:
                            res = _book(w, prof, target, court, total)
        except LoginFailed as e:
            res = Result(ERROR, str(e))
        except Exception as e:
            log.exception("court attempt failed")
            if getattr(page, "_pbp_confirm_clicked", False):
                res = Result(UNVERIFIED, f"error after BOOK: {type(e).__name__}", res.total)
            else:
                msg = str(e)[:300]
                if cfg.password:
                    msg = msg.replace(cfg.password, "***")
                res = Result(ERROR, f"{type(e).__name__}: {msg}", res.total)
        rec.step(page, f"end-{res.status}")
        res.screenshot = rec.final(page, res.status)
        browser.close()
        return res
