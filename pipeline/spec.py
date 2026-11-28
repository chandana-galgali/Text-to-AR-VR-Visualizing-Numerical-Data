"""The chart specification: the single JSON contract between the pipeline and
every renderer (the WebXR viewer reads it; /api/export/ flattens it for other clients).

```json
{
  "version": 1,
  "title": "...",
  "chart_type": "bar" | "line",
  "x": {"field": "Year", "label": "Year", "kind": "temporal", "values": ["2019-20", ...]},
  "y": {"label": "Value (in Number)", "fields": ["Student Enrolment"]},
  "series": [{"name": "Student Enrolment", "values": [73391, ...]}],
  "truncated": {"points": 0, "series": 0},
  "recommendation": {...}, "extraction": {...}, "axis_notes": [...]
}
```
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .profile import AxisMapping, Series

MAX_POINTS = {"bar": 30, "line": 60}
MAX_SERIES = {"bar": 6, "line": 6}


def _top_series(series: List[Series], n: int) -> List[Series]:
    if len(series) <= n:
        return series
    scored = sorted(series, key=lambda s: sum(abs(v) for v in s.values if v is not None), reverse=True)
    keep = {id(s) for s in scored[:n]}
    return [s for s in series if id(s) in keep]


def build_spec(mapping: AxisMapping, chart_type: str, title: str = "", y_label: str = "",
               recommendation: Optional[Dict[str, Any]] = None, extraction: Optional[Dict[str, Any]] = None,
               x_label: str = "") -> Dict[str, Any]:
    series = [s for s in mapping.series if any(v is not None for v in s.values)]
    max_series = MAX_SERIES.get(chart_type, 6)
    kept_series = _top_series(series, max_series)
    x_values = list(mapping.x_values)
    max_points = MAX_POINTS.get(chart_type, 30)
    dropped_points = 0
    if len(x_values) > max_points and kept_series:
        primary = kept_series[0].values
        if mapping.x_kind == "temporal":
            idx = list(range(len(x_values) - max_points, len(x_values)))  # most recent periods
        else:
            order = sorted(range(len(x_values)), key=lambda i: primary[i] if primary[i] is not None else float("-inf"),
                           reverse=True)
            idx = sorted(order[:max_points])
        dropped_points = len(x_values) - len(idx)
        x_values = [x_values[i] for i in idx]
        kept_series = [Series(s.name, [s.values[i] for i in idx]) for s in kept_series]
    if not y_label:
        y_label = kept_series[0].name if len(kept_series) == 1 else "Value"
    notes = list(mapping.notes)
    if dropped_points:
        notes.append(f"showing {len(x_values)} of {len(mapping.x_values)} points "
                     + ("(most recent)" if mapping.x_kind == "temporal" else "(largest values)"))
    if len(kept_series) < len(series):
        notes.append(f"showing the {len(kept_series)} largest of {len(series)} series")
    return {
        "version": 1,
        "title": title or _auto_title(mapping, kept_series),
        "chart_type": chart_type,
        "x": {"field": mapping.x_field, "label": x_label or mapping.x_field, "kind": mapping.x_kind, "values": x_values},
        "y": {"label": y_label, "fields": [s.name for s in kept_series]},
        "series": [{"name": s.name, "values": [None if v is None else float(v) for v in s.values]} for s in kept_series],
        "truncated": {"points": dropped_points, "series": len(series) - len(kept_series)},
        "axis_notes": notes,
        "recommendation": recommendation or {},
        "extraction": extraction or {},
    }


def _auto_title(mapping: AxisMapping, series: List[Series]) -> str:
    if len(series) == 1:
        name = series[0].name
        if name.lower() in ("value", "values"):
            return f"Value by {mapping.x_field}"
        return f"{name} by {mapping.x_field}"
    return f"{', '.join(s.name for s in series[:3])}{'…' if len(series) > 3 else ''} by {mapping.x_field}"


def validate_spec(spec: Dict[str, Any]) -> List[str]:
    """Return a list of problems (empty when the spec is renderable)."""
    problems = []
    if spec.get("chart_type") not in ("bar", "line"):
        problems.append("chart_type must be bar or line")
    xs = spec.get("x", {}).get("values")
    if not isinstance(xs, list) or not xs:
        problems.append("x.values must be a non-empty list")
    series = spec.get("series")
    if not isinstance(series, list) or not series:
        problems.append("series must be a non-empty list")
    else:
        for s in series:
            if not isinstance(s.get("values"), list) or (xs and len(s["values"]) != len(xs)):
                problems.append(f"series {s.get('name')!r} must have one value per x value")
    return problems


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]
