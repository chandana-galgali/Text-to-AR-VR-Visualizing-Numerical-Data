"""Parsing numbers the way they appear in Indian government tables and prose.

Handles Indian digit grouping (``1,23,841``), currency prefixes (``Rs.``,
``₹``, ``US$``), percent signs, footnote markers (``2017-18 (P)``) and
not-reported markers (``NR``, ``-``, ``NA``).  Scale words such as *crore* or
*lakh* are deliberately **not** multiplied out: OGD tables keep values in the
unit stated in the axis label ("Figures in Rs. Crore"), and the pipeline keeps
that unit as metadata instead.
"""
from __future__ import annotations

import math
import re
from typing import Any, Optional

_MISSING = {"", "-", "--", "—", "na", "n.a.", "n/a", "nr", "nil", "none", "null", "nan", "*", "#"}
_CURRENCY = re.compile(r"^(rs\.?|inr|₹|us\$|usd|\$|€|£)\s*", re.IGNORECASE)
_NUMBER = re.compile(r"^[-+]?(\d{1,3}(,\d{2,3})+|\d+)(\.\d+)?$")


def parse_number(value: Any) -> Optional[float]:
    """Return ``value`` as a float, or ``None`` when it is not numeric."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return None
        return float(value)
    if not isinstance(value, str):
        return None
    s = value.strip()
    if s.lower() in _MISSING:
        return None
    s = _CURRENCY.sub("", s)
    s = re.sub(r"\s*(%|percent|per cent)$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*\*+$", "", s)  # footnote stars
    s = s.replace(" ", "")
    if not _NUMBER.match(s):
        return None
    try:
        return float(s.replace(",", ""))
    except ValueError:
        return None


def is_missing_marker(value: Any) -> bool:
    """True for placeholders such as ``NR``, ``-`` or ``N.A.`` (not for real text)."""
    return value is None or (isinstance(value, str) and value.strip().lower() in _MISSING)


def is_number(value: Any) -> bool:
    return parse_number(value) is not None


def format_number(x: float) -> str:
    """Compact human formatting used in labels (keeps integers integral)."""
    if x is None:
        return ""
    if float(x).is_integer():
        return f"{int(x):,}"
    return f"{x:,.2f}".rstrip("0").rstrip(".")
