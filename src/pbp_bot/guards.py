"""Safety guards. These are the ONLY gate in front of the CONFIRM click.

Hard stop: we confirm only when every parsed total is within the price guard and
exactly one session (the target) is selected. Anything unparsable is unsafe.

The price guard defaults to EXACTLY $0.00. config.parse_safety() only lets it go
above zero when BOTH safety.max_charge > 0 AND safety.allow_paid_bookings = true
are set, and never above config.MAX_CHARGE_CEILING. There is no env var or CLI
flag that raises it.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_MONEY = re.compile(r"^\s*\$\s*(\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)\s*$")
ZERO = Decimal("0")


def parse_money(text: str | None) -> Decimal | None:
    """Parse '$ 0.00' -> Decimal('0.00'). Returns None for anything else (incl. negatives)."""
    if not text:
        return None
    m = _MONEY.match(text.replace("\xa0", " "))
    if not m:
        return None
    try:
        return Decimal(m.group(1).replace(",", ""))
    except InvalidOperation:
        return None


def is_free_total(text: str | None) -> bool:
    """True only for an exact zero amount such as '$ 0.00' / '$0.00' / '$0'."""
    return is_within_limit(text, ZERO)


def is_within_limit(text: str | None, max_charge: Decimal) -> bool:
    """True only when the text parses as money and is <= max_charge."""
    v = parse_money(text)
    return v is not None and v <= max_charge


def check_confirm_allowed(total_texts: list[str], sessions_count: int | None,
                          max_charge: Decimal = ZERO) -> tuple[bool, str]:
    """Decide whether CONFIRM may be clicked.

    total_texts: every 'Total charged' value read from the checkout (summary + footer);
                 all must be present and all must be <= max_charge ($0.00 by default).
    sessions_count: number of sessions selected; must be exactly 1.
    """
    limit = f"${max_charge:.2f}"
    if not total_texts:
        return False, "total not found on checkout"
    for t in total_texts:
        if not is_within_limit(t, max_charge):
            return False, (f"total is not $0.00 (saw {t!r})" if max_charge == ZERO
                           else f"total above guard {limit} or unreadable (saw {t!r})")
    if sessions_count != 1:
        return False, f"expected exactly 1 session selected, saw {sessions_count!r}"
    return True, ("total $0.00 and 1 session" if max_charge == ZERO
                  else f"total <= {limit} and 1 session")
