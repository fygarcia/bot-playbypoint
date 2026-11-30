"""Browser flow (headless Playwright/Chromium). One `attempt()` = one full pass:

login -> program page -> BOOK THIS OPEN PLAY -> select player -> Next
-> select target date card -> Next -> checkout: read total -> (guard) -> CONFIRM

All site/account specifics (sign-in URL, button text, player name, timezone, price
guard) come from Config, nothing club-specific is hardcoded here.

Selectors come from live captures of the site (Nov 4, 2026). The booking modal is a
React "ClinicStepper" with three TabStepperItem panes (player / date / checkout); the
active pane has class `TabStepperItem active`.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

from .config import Config, Program
from .guards import check_confirm_allowed
from .idempotency import already_booked_on_site, session_for_date
from .schedule import card_labels

log = logging.getLogger("pbp")
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/140.0.0.0 Safari/537.36")
MODAL = ".modal.visible .ClinicStepper"
ACTIVE = f"{MODAL} .TabStepperItem.active"

# Outcome codes
BOOKED, DRY_RUN_OK, ALREADY, NOT_OPEN, FULL, UNSAFE, ERROR = (
    "BOOKED", "DRY_RUN_OK", "ALREADY_BOOKED", "NOT_OPEN_YET", "FULL", "ABORT_UNSAFE", "ERROR")
# Once CONFIRM has been clicked we never retry (avoids double booking), even on errors.
UNVERIFIED = "CONFIRM_CLICKED_UNVERIFIED"
RETRYABLE = {NOT_OPEN, ERROR}


class LoginFailed(RuntimeError):
    """The site kept us on the sign-in page. Never carries the password."""


@dataclass
class Result:
    status: str
    detail: str = ""
    total: str | None = None
    screenshot: str | None = None


class Recorder:
    """Saves a screenshot per run and (with --capture) full DOM + screenshot per step."""

    def __init__(self, cfg: Config, capture: bool, tag: str):
        self.capture = capture
        self.n = 0
        self.cap_dir = cfg.captures / tag
        self.shot_dir = cfg.screenshots
        self.tag = tag

    def step(self, page: Page, name: str) -> None:
        if not self.capture:
            return
        self.n += 1
        self.cap_dir.mkdir(parents=True, exist_ok=True)
        base = self.cap_dir / f"{self.n:02d}-{name}"
        try:
            base.with_suffix(".html").write_text(page.content(), encoding="utf-8")
            page.screenshot(path=str(base.with_suffix(".png")), full_page=True)
        except Exception as e:  # capture must never break a booking
            log.warning("capture %s failed: %s", name, e)

    def final(self, page: Page, status: str) -> str | None:
        self.shot_dir.mkdir(parents=True, exist_ok=True)
        p = self.shot_dir / f"{self.tag}-{status}.png"
        try:
            page.screenshot(path=str(p), full_page=True)
            return str(p)
        except Exception as e:
            log.warning("final screenshot failed: %s", e)
            return None


def _launch(p, cfg: Config):
    # Full Chromium in new-headless mode: the old headless shell is stopped by
    # Cloudflare's bot check on this site, full Chromium passes.
    browser = p.chromium.launch(channel="chromium", headless=True,
                                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
    ctx = browser.new_context(user_agent=UA, viewport={"width": 1280, "height": 900},
                              timezone_id=cfg.timezone, locale="en-US")
    return browser, ctx


def login(page: Page, cfg: Config, rec: Recorder) -> None:
    page.goto(cfg.sign_in_url, wait_until="domcontentloaded")
    page.wait_for_selector("#user_email", timeout=45_000)  # waits out Cloudflare check
    rec.step(page, "signin")
    page.fill("#user_email", cfg.email)
    page.fill("#user_password", cfg.password)
    page.click("input[type=submit][name=commit]")
    try:
        page.wait_for_url(lambda u: "sign_in" not in u, timeout=45_000)
    except Exception:
        # Still on the sign-in page: wrong email/password (or a site-side block).
        raise LoginFailed("sign-in did not complete - check email/password "
                          "(uv run pbp-bot check-credentials)") from None
    log.info("logged in -> %s", page.url.split("?")[0])


def open_modal(page: Page, cfg: Config, program: Program, rec: Recorder) -> dict:
    page.goto(program.url, wait_until="domcontentloaded")
    btn = page.get_by_text(cfg.book_button_text, exact=False).first
    btn.wait_for(timeout=45_000)
    rec.step(page, "program")
    btn.click()
    page.wait_for_selector(f"{MODAL} [data-react-class], .modal.visible [data-react-props]",
                           state="attached", timeout=30_000)
    page.wait_for_selector(ACTIVE, timeout=30_000)
    raw = page.locator(".modal.visible [data-react-props]").first.get_attribute("data-react-props")
    rec.step(page, "modal-player")
    return json.loads(raw or "{}")


def click_next(page: Page) -> None:
    nxt = page.locator(f"{ACTIVE} .TabStepperItemFooter .ui.button.primary").filter(has_text="Next")
    nxt.first.wait_for(timeout=15_000)
    if "disabled" in (nxt.first.get_attribute("class") or ""):
        raise RuntimeError("Next button is disabled")
    nxt.first.click()
    page.wait_for_timeout(1200)


def select_player(page: Page, cfg: Config, rec: Recorder) -> None:
    page.locator(f"{ACTIVE} .ChildrenList label").filter(has_text=cfg.player_name).first.click()
    page.wait_for_timeout(600)
    rec.step(page, "player-selected")
    click_next(page)
    page.locator(ACTIVE).filter(has_text="Select Date").wait_for(timeout=15_000)
    rec.step(page, "date-step")


# JS: locate the card for (month header, card name) inside the active pane and
# return its class + text so Python can decide; tag it for clicking.
_FIND_CARD = """([month, name]) => {
  const pane = document.querySelector('.modal.visible .TabStepperItem.active');
  if (!pane) return null;
  for (const g of pane.querySelectorAll('.sessionsGroupedByMonth')) {
    const m = g.querySelector('.monthName');
    if (!m || m.textContent.trim() !== month) continue;
    for (const c of g.querySelectorAll('.ClinicSessionCardItem')) {
      const n = c.querySelector('.name');
      if (n && n.textContent.trim() === name) {
        c.setAttribute('data-pbp-target', '1');
        return {cls: c.className, text: c.innerText};
      }
    }
  }
  return null;
}"""


def _sessions_selected(page: Page) -> int | None:
    t = page.locator(f"{ACTIVE} .TabStepperItemFooter").first.inner_text()
    m = re.search(r"Sessions\s*(\d+)", t)
    return int(m.group(1)) if m else None


def select_date(page: Page, target: date, rec: Recorder) -> str | None:
    """Click the target date card. Returns None on success or an outcome code."""
    month, name = card_labels(target)
    info = page.evaluate(_FIND_CARD, [month, name])
    if not info:
        return NOT_OPEN  # card not listed (yet)
    cls, text = info["cls"], info["text"].lower()
    log.info("date card %s %s: class=%r text=%r", month, name, cls, " ".join(text.split()))
    # NOTE: a card labelled "booked" is NOT proof of a booking for that date. Live
    # capture (Nov 4 2026) showed every future card disabled + "booked" while the
    # account held its one allowed upcoming session. Real idempotency comes from the
    # program data (lesson_attendances) checked before this step, so here a disabled
    # card simply means "not selectable yet" -> retry until the deadline.
    if "full" in text or "add_waitlist" in cls:
        return FULL  # never join a waitlist
    if "disabled" in cls.split():
        return NOT_OPEN
    page.locator("[data-pbp-target='1']").first.click()
    page.wait_for_timeout(800)
    rec.step(page, "date-selected")
    n = _sessions_selected(page)
    if n != 1:
        raise RuntimeError(f"after selecting date, sessions selected = {n!r} (expected 1)")
    click_next(page)
    page.locator(ACTIVE).filter(has_text="Checkout").wait_for(timeout=15_000)
    rec.step(page, "checkout")
    return None


def read_checkout(page: Page) -> tuple[list[str], int | None, str]:
    """Return (all 'Total charged' values, sessions in summary, summary text)."""
    pane = page.locator(ACTIVE).first
    totals: list[str] = []
    # EVERY "Total charged" cell (summary rows + footer) is collected; the guard requires
    # all of them to pass, so an extra row with a price can never slip through.
    for cell in pane.locator("table tr").filter(has_text="Total charged").locator("td.right").all():
        totals.append(cell.inner_text().strip())
    for cell in pane.locator(".TabStepperItemFooter .text.huge").all():
        totals.append(cell.inner_text().strip())
    summary = pane.locator("table").first.inner_text() if pane.locator("table").count() else ""
    m = re.search(r"-\s*(\d+)\s+Sessions?", summary)
    return totals, (int(m.group(1)) if m else None), summary


def attempt(cfg: Config, program: Program, target: date, *, dry_run: bool, capture: bool,
            tag: str) -> Result:
    rec = Recorder(cfg, capture, tag)
    with sync_playwright() as p:
        browser, ctx = _launch(p, cfg)
        page = ctx.new_page()
        page.set_default_timeout(30_000)
        res = Result(ERROR, "not started")
        try:
            login(page, cfg, rec)
            props = open_modal(page, cfg, program, rec)
            iso = target.isoformat()
            if already_booked_on_site(props, iso):
                res = Result(ALREADY, f"site shows a booking for {iso}")
            elif not session_for_date(props, iso):
                res = Result(NOT_OPEN, f"no session for {iso} in program data")
            else:
                select_player(page, cfg, rec)
                code = select_date(page, target, rec)
                if code:
                    res = Result(code, f"date card {iso}: {code}")
                else:
                    totals, n_sum, summary = read_checkout(page)
                    ok, why = check_confirm_allowed(totals, n_sum, cfg.max_charge)
                    shown = totals[0] if totals else None
                    log.info("checkout totals=%r sessions=%r -> %s", totals, n_sum, why)
                    if not ok:
                        res = Result(UNSAFE, why, shown)
                    elif dry_run:
                        res = Result(DRY_RUN_OK, f"stopped before CONFIRM ({why})", shown)
                    else:
                        res = _confirm(page, cfg, program, target, rec, shown)
        except Exception as e:
            log.exception("attempt failed")
            if getattr(page, "_pbp_confirm_clicked", False):
                res = Result(UNVERIFIED, f"error after CONFIRM: {type(e).__name__}", res.total)
            else:
                msg = str(e)[:300].replace(cfg.password, "***") if cfg.password else str(e)[:300]
                res = Result(ERROR, f"{type(e).__name__}: {msg}", res.total)
        rec.step(page, f"end-{res.status}")
        res.screenshot = rec.final(page, res.status)
        browser.close()
        return res


def _confirm(page: Page, cfg: Config, program: Program, target: date, rec: Recorder,
             total: str | None) -> Result:
    btn = page.locator(f"{ACTIVE} .TabStepperItemFooter .ui.button.primary").filter(has_text="Confirm")
    if "disabled" in (btn.first.get_attribute("class") or ""):
        return Result(UNSAFE, "Confirm button disabled", total)
    page._pbp_confirm_clicked = True  # set BEFORE clicking: any later failure is non-retryable
    btn.first.click()  # <-- the only real booking action in the codebase
    page.wait_for_timeout(6000)
    rec.step(page, "after-confirm")
    # Verify by reloading program data: the booking must now appear.
    props = open_modal(page, cfg, program, rec)
    if already_booked_on_site(props, target.isoformat()):
        return Result(BOOKED, f"confirmed and verified for {target.isoformat()}", total)
    return Result(UNVERIFIED, "clicked CONFIRM but booking not visible afterwards - check manually", total)


def run_tag(cfg: Config, program: Program, target: date) -> str:
    return f"{datetime.now(cfg.tz):%Y%m%d-%H%M%S}-{program.key}-{target.isoformat()}"


def check_login(cfg: Config) -> tuple[bool, str]:
    """Sign in once (headless) and report success. Used by `pbp-bot check-credentials`."""
    rec = Recorder(cfg, False, "check")
    with sync_playwright() as p:
        browser, ctx = _launch(p, cfg)
        page = ctx.new_page()
        try:
            login(page, cfg, rec)
            return True, "signed in OK"
        except LoginFailed as e:
            return False, str(e)
        except Exception as e:
            return False, f"{type(e).__name__} while signing in (site down or Cloudflare check?)"
        finally:
            browser.close()
