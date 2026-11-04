"""Safety guards. These are the ONLY gate in front of the CONFIRM click.

Hard stop: we confirm only when the parsed total is EXACTLY $0.00 and exactly
one session (the target) is selected. Anything unparsable is treated as unsafe.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

_MONEY = re.compile(r"^\s*\$\s*(\d{1,6}(?:,\d{3})*(?:\.\d{1,2})?)\s*$")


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
    v = parse_money(text)
    return v is not None and v == Decimal("0")


def check_confirm_allowed(total_texts: list[str], sessions_count: int | None) -> tuple[bool, str]:
    """Decide whether CONFIRM may be clicked.

    total_texts: every 'Total charged' value read from the checkout (summary + footer);
                 all must be present and all must be exactly $0.00.
    sessions_count: number of sessions selected; must be exactly 1.
    """
    if not total_texts:
        return False, "total not found on checkout"
    for t in total_texts:
        if not is_free_total(t):
            return False, f"total is not $0.00 (saw {t!r})"
    if sessions_count != 1:
        return False, f"expected exactly 1 session selected, saw {sessions_count!r}"
    return True, "total $0.00 and 1 session"
