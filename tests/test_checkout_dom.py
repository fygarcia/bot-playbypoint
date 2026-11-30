"""Checks the checkout reader against markup copied from the live site's Checkout pane
(captured Nov 4 2026; card details removed). Needs Playwright's Chromium installed."""
import pytest

from pbp_bot.guards import check_confirm_allowed

pw = pytest.importorskip("playwright.sync_api")

PANE = """<div class="ui modal visible"><div class="ClinicStepper"><div class="TabStepperContent">
<div class="TabStepperItem active"><div class="TabStepperItemContent"><h1 class="pbc title mb0">Checkout</h1>
<table class="ui very basic unstackable table text mt0"><tbody>
<tr class="text greyblue"><td><div>Morning Open Play Mon-Fri 7:30am-11:45am - {n} Sessions</div></td><td class="text right"><span></span></td></tr>
<tr class="text semi bold"><td>Sub Total</td><td class="text right nowrap">$ {t} </td></tr>
<tr class="text semi bold"><td>Tax</td><td class="text right nowrap">$ 0.00</td></tr>
<tr class="text green semi bold"><td>Total charged</td><td class="text right nowrap">$ {t} </td></tr>
</tbody></table></div>
<div class="TabStepperItemFooter"><div><div><div>Total charged</div><div class="text huge green"> $ {f} </div></div></div>
<div><div class="text center"><div class="ui button primary">Confirm</div></div></div></div></div></div></div></div>"""


@pytest.fixture(scope="module")
def page():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception:
            pytest.skip("chromium not installed")
        yield b.new_page()
        b.close()


@pytest.mark.parametrize("n,t,f,ok", [
    (1, "0.00", "0.00", True),
    (1, "10.00", "10.00", False),
    (1, "0.00", "10.00", False),
    (0, "0.00", "0.00", False),
    (2, "0.00", "0.00", False),
])
def test_read_checkout(page, n, t, f, ok):
    from pbp_bot.flow import read_checkout
    page.set_content(PANE.format(n=n, t=t, f=f))
    totals, sessions, _ = read_checkout(page)
    assert len(totals) == 2
    assert check_confirm_allowed(totals, sessions)[0] is ok


def test_every_total_row_is_checked(page):
    """An extra summary row with a price must make the guard refuse (all totals are read)."""
    from pbp_bot.flow import read_checkout
    html = PANE.format(n=1, t="0.00", f="0.00").replace(
        "</tbody>", '<tr class="text green semi bold"><td>Total charged</td>'
                    '<td class="text right nowrap">$ 12.00</td></tr></tbody>')
    page.set_content(html)
    totals, sessions, _ = read_checkout(page)
    assert len(totals) == 3
    assert check_confirm_allowed(totals, sessions)[0] is False
