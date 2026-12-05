"""Dismiss onboarding / marketing pop-ups that PlayByPoint shows over any page.

Seen live (Dec 5 2026, Felipe's account): about a second after login the club page opens a
first-visit dialog, "You're all set for <club>!", with a Start button, a "Maybe later"
SPAN (not a <button>, not a link) and a round close X (aria-label="Close"). While it is
open it intercepts every click, so the sidebar and the booking widget stop working.

`dismiss_overlays(page)` closes such a dialog and is a no-op when none is shown:

    1. click "Maybe later" / "Not now" / "No thanks" / "Skip" (matched by visible text, so it
       works for a span, link or button);
    2. else click the close X (aria-label "Close" or a data-testid containing "close");
    3. else press Escape.

It NEVER clicks "Start" or any other action button, and it only looks at dialogs
(role="dialog" / aria-modal="true"), so normal page content is left alone. Call it only
right after a navigation, never in the middle of a booking step (a dialog the booking
flow itself opened, such as the player picker, would be closed too).

It must never fail a run: every Playwright error inside is swallowed (debug-logged).
"""
from __future__ import annotations

import logging
import re

from playwright.sync_api import Frame, Locator, Page

log = logging.getLogger("pbp")

DIALOG = "[role='dialog'], [aria-modal='true']"
# Polite 'not now' choices, tried in order. Never 'Start' / 'Get started' / 'Continue'.
LATER = re.compile(r"^\s*(maybe later|not now|no,? thanks|skip(?: for now)?)\s*$", re.I)
CLOSE = "[aria-label='Close' i], [aria-label='Dismiss' i], [data-testid*='close' i]"
MAX_ACTIONS = 5  # a dialog that keeps coming back is left alone after this many closes


def _visible_dialogs(page: Page) -> list[tuple[Frame, Locator]]:
    """Every visible dialog in the page and its iframes (the club page is an iframe)."""
    found = []
    for fr in page.frames:
        try:
            if fr.is_detached() or "stripe" in fr.url:
                continue
            loc = fr.locator(DIALOG)
            for i in range(loc.count()):
                if loc.nth(i).is_visible():
                    found.append((fr, loc.nth(i)))
        except Exception as e:  # frame navigated or detached while we looked
            log.debug("dialog scan skipped a frame: %s", e)
    return found


def _close_one(page: Page, dialog: Locator) -> str:
    """Close one dialog; returns how ('later', 'close-x', 'escape')."""
    later = dialog.get_by_text(LATER)
    if later.count() and later.first.is_visible():
        later.first.click(timeout=3000)
        return "later"
    x = dialog.locator(CLOSE)
    if x.count() and x.first.is_visible():
        x.first.click(timeout=3000)
        return "close-x"
    page.keyboard.press("Escape")
    return "escape"


def dismiss_overlays(page: Page, wait_ms: int = 2500, poll_ms: int = 250) -> int:
    """Close onboarding/marketing dialogs; returns how many were closed (0 = nothing shown).

    Dialogs render late (about 1 s after the page loads), so wait up to `wait_ms` for one to
    appear; once one was closed, keep looking until a poll finds none (a second one may follow).
    A page without a dialog costs `wait_ms` and nothing else.
    """
    closed, waited = 0, 0
    while True:
        try:
            dialogs = _visible_dialogs(page)
            if dialogs and closed < MAX_ACTIONS:
                _, dialog = dialogs[0]
                how = _close_one(page, dialog)
                closed += 1
                log.info("dismissed an on-site dialog (%s)", how)
                page.wait_for_timeout(500)   # let the close animation finish
                continue
            if dialogs:                      # still there after MAX_ACTIONS: give up quietly
                log.warning("an on-site dialog keeps reappearing; leaving it")
                return closed
        except Exception as e:  # cosmetic: never fail a booking on a pop-up
            log.debug("dialog dismissal skipped: %s", e)
        if waited >= wait_ms:
            return closed
        page.wait_for_timeout(poll_ms)
        waited += poll_ms
