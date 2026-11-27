"""Lenient JSON parsing.

The OGD knowledge-base spreadsheet stores each table as a JSON string inside an
Excel cell.  Several cells are not valid JSON: Excel truncates cells at 32,767
characters, some tables were shortened by hand with ``...`` placeholders, and a
few have trailing commas.  LLM output has the same kinds of problems (code
fences, prose around the JSON).  ``lenient_loads`` repairs these cases and
reports what it had to do, so callers can surface a warning instead of
silently pretending the data was clean.
"""
from __future__ import annotations

import json
import re
from typing import Any, List, Tuple

_ELLIPSIS_LINE = re.compile(r"^\s*(\.\.\.|…)\s*,?\s*$", re.MULTILINE)
_TRAILING_COMMA = re.compile(r",(\s*[}\]])")
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")


def _first_json_start(text: str) -> int:
    idx = [i for i in (text.find("["), text.find("{")) if i != -1]
    return min(idx) if idx else -1


def lenient_loads(text: Any) -> Tuple[Any, List[str]]:
    """Parse ``text`` as JSON, repairing common damage.

    Returns ``(value, repairs)`` where ``repairs`` lists the fixes applied.
    Raises ``ValueError`` if nothing parseable can be recovered.
    """
    if not isinstance(text, str):
        raise ValueError("not a string")
    repairs: List[str] = []
    s = text.strip()
    if s.startswith("```"):
        s = _FENCE.sub("", s).strip()
        repairs.append("removed code fence")
    start = _first_json_start(s)
    if start == -1:
        raise ValueError("no JSON object or array found")
    if start > 0:
        repairs.append("dropped text before JSON")
        s = s[start:]

    try:
        return json.loads(s), repairs
    except json.JSONDecodeError:
        pass

    cleaned = _ELLIPSIS_LINE.sub("", s)
    if cleaned != s:
        repairs.append("removed '...' placeholder rows")
    cleaned2 = _TRAILING_COMMA.sub(r"\1", cleaned)
    if cleaned2 != cleaned:
        repairs.append("removed trailing commas")
    cleaned = cleaned2
    try:
        return json.loads(cleaned), repairs
    except json.JSONDecodeError:
        pass

    # Trailing prose after a complete value: use raw_decode.
    try:
        value, _end = json.JSONDecoder().raw_decode(cleaned)
        repairs.append("dropped text after JSON")
        return value, repairs
    except json.JSONDecodeError:
        pass

    # Truncated array of objects: cut after the last complete object.
    if cleaned.lstrip().startswith("["):
        positions = [m.start() for m in re.finditer(r"}", cleaned)]
        for pos in reversed(positions[-400:]):
            candidate = _TRAILING_COMMA.sub(r"\1", cleaned[: pos + 1].rstrip().rstrip(",") + "\n]")
            try:
                value = json.loads(candidate)
            except json.JSONDecodeError:
                continue
            if isinstance(value, list) and value:
                repairs.append("truncated input: kept rows up to the last complete object")
                return value, repairs
    raise ValueError("could not repair JSON")
