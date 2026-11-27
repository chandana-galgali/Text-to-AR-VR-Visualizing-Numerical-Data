"""Signals read from the user's own words.

The text that accompanies numbers usually says how the data is organised
("State/UT-wise ...", "year-wise ...", "from 2019-20 to 2023-24", "increased")
and sometimes names the chart outright ("as a line graph").  These cues are
used for axis selection and as one input to the chart-type decision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional

TEMPORAL_WORDS = {
    "year", "years", "yearly", "annual", "annually", "month", "months", "monthly", "quarter",
    "quarterly", "week", "weekly", "day", "daily", "time", "period", "fy", "date", "decade",
}

_WISE = re.compile(r"([A-Za-z][A-Za-z/&.()]*(?:\s+[A-Za-z][A-Za-z/&.()]*){0,2})[\s-]+wise\b", re.IGNORECASE)
_EXPLICIT = re.compile(r"\b(bar|column|line|pie|doughnut|donut)\s+(chart|graph|plot|diagram)\b", re.IGNORECASE)
_RANGE = re.compile(r"\bfrom\s+(?:the\s+)?(?:year\s+)?(19|20)\d{2}", re.IGNORECASE)
_TREND = re.compile(
    r"\b(trend|over the years|over time|year[- ]on[- ]year|growth|grew|increas\w*|decreas\w*|declin\w*|"
    r"rose|risen|fell|fallen|dropped|jumped|progress\w*|cagr|compound annual|monthly|annual\w*)\b",
    re.IGNORECASE)
_COMPARE = re.compile(r"\b(top\s+\d+|highest|lowest|compar\w*|ranking|ranked|versus|vs\.?|among)\b", re.IGNORECASE)


@dataclass
class TextCues:
    wise_terms: List[str] = field(default_factory=list)
    explicit_chart: Optional[str] = None
    trend: int = 0
    compare: int = 0
    has_range: bool = False

    @property
    def primary_wise(self) -> Optional[str]:
        return self.wise_terms[0] if self.wise_terms else None

    @property
    def wise_is_temporal(self) -> Optional[bool]:
        term = self.primary_wise
        if term is None:
            return None
        return any(w in TEMPORAL_WORDS for w in re.split(r"[^a-z]+", term.lower()) if w)


def read_cues(text: str) -> TextCues:
    text = text or ""
    cues = TextCues()
    for m in _WISE.finditer(text):
        phrase = m.group(1).strip()
        # keep only the head noun(s) right before "-wise": "shows State/UT" -> "State/UT"
        words = phrase.split()
        head = words[-1]
        if head.lower() in {"the", "a", "of", "and"} and len(words) > 1:
            head = words[-2]
        cues.wise_terms.append(head)
    m = _EXPLICIT.search(text)
    if m:
        kind = m.group(1).lower()
        cues.explicit_chart = {"column": "bar", "doughnut": "pie", "donut": "pie"}.get(kind, kind)
    cues.trend = len(_TREND.findall(text))
    cues.compare = len(_COMPARE.findall(text))
    cues.has_range = bool(_RANGE.search(text))
    return cues
