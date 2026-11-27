"""Axis mapping: decide which field goes on the X axis and which numeric
fields become Y series.

Steps
-----
1. Classify every column: identifier (``Sl. No.``), constant metadata
   (``AreaName = India``), dimension (text or time) or measure (numeric).
2. Drop aggregate rows (``Total``, ``Grand Total``, ``All India``) so they do
   not dwarf the real data points.
3. Choose the orientation.  Government tables are often *wide*: one row per
   entity and one column per year (``2011-12 … 2017-18``).  If the text says
   the data is year-wise, or there are many period columns, the table is
   pivoted so time runs along X and each entity becomes a series.
4. Choose X among the dimensions, guided by "<something>-wise" cues in the
   text, otherwise the most granular dimension.  A second, low-cardinality
   dimension (e.g. ``year`` with two values next to ``State``) becomes the
   series split.

Everything is recorded in ``AxisMapping.notes`` so the UI can explain itself.
"""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .cues import TextCues, read_cues
from .numbers import is_missing_marker, parse_number
from .table import Table

_ID_NAME = re.compile(
    r"^\s*(s\.?\s*no\.?|sl\.?\s*no\.?|sr\.?\s*no\.?|serial(\s*(no|number))?|s\.?\s*n\.?|#|id|"
    r"index|area\s*id|subgroup\s*order|row(\s*no)?)\s*$", re.IGNORECASE)
_TOTAL_HEADER = re.compile(r"^\s*(grand\s+)?total(\s*[-:(].*)?\s*$", re.IGNORECASE)
_TOTAL = re.compile(r"^\s*(grand\s+total|total|all\s+india|all\s+states|overall|sum|india\s+total)\b", re.IGNORECASE)
_YEAR = r"(?:1[89]|20)\d{2}"
_TEMPORAL_VALUE = [
    re.compile(rf"^{_YEAR}(\s*[-–/]\s*(\d{{2}}|\d{{4}}))?\b.*$"),
    re.compile(r"^(fy|ay|kms|cy|q[1-4])\s*[-']?\s*\d{2,4}", re.IGNORECASE),
    re.compile(rf"^q[1-4]\s*[-']?\s*({_YEAR}|\d{{2}})?$", re.IGNORECASE),
    re.compile(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?([\s\-'/,]*\d{2,4})?$", re.IGNORECASE),
    re.compile(r"^(week|wk|day|month|quarter|year)\s*\d+$", re.IGNORECASE),
    re.compile(r"^(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(day|sday|nesday|rsday|urday)?\.?$", re.IGNORECASE),
    re.compile(rf"^\d{{1,2}}[-/]\d{{1,2}}[-/]({_YEAR}|\d{{2}})$"),
]
_TEMPORAL_NAME = re.compile(r"\b(year|years|yr|month|months|period|time\s*period|timeperiod|date|quarter|fy|"
                            r"financial year|academic year|week|day)\b", re.IGNORECASE)
_PERIOD_IN_HEADER = re.compile(rf"({_YEAR}(?:\s*[-–/]\s*(?:\d{{4}}|\d{{2}}))?)")
_PERCENT_NAME = re.compile(r"(%|percent|percentage|share|ratio|rate)", re.IGNORECASE)


def is_temporal_value(v: Any) -> bool:
    if v is None:
        return False
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v).is_integer() and 1800 <= v <= 2100
    s = str(v).strip()
    return any(p.match(s) for p in _TEMPORAL_VALUE)


def is_total_label(v: Any) -> bool:
    return isinstance(v, str) and bool(_TOTAL.match(v))


def _norm_words(s: str) -> List[str]:
    words = re.split(r"[^a-z]+", s.lower())
    out = []
    for w in words:
        if not w:
            continue
        for suf in ("ies", "es", "s"):
            if w.endswith(suf) and len(w) > len(suf) + 2:
                w = w[: -len(suf)] + ("y" if suf == "ies" else "")
                break
        out.append(w)
    return out


@dataclass
class ColumnInfo:
    name: str
    role: str  # id | constant | dimension | measure | empty
    numeric_ratio: float
    unique_ratio: float
    temporal: bool
    n_unique: int


@dataclass
class Series:
    name: str
    values: List[Optional[float]]

    def to_dict(self):
        return {"name": self.name, "values": self.values}


@dataclass
class AxisMapping:
    x_field: str
    x_kind: str  # temporal | categorical | index
    x_values: List[str]
    series: List[Series]
    orientation: str  # long | pivoted | split
    y_fields: List[str]
    notes: List[str] = field(default_factory=list)
    dropped_rows: List[str] = field(default_factory=list)
    dropped_columns: Dict[str, List[str]] = field(default_factory=dict)
    period_measures: List[str] = field(default_factory=list)

    @property
    def n_points(self) -> int:
        return len(self.x_values)

    @property
    def n_series(self) -> int:
        return len(self.series)

    def all_values(self) -> List[float]:
        return [v for s in self.series for v in s.values if v is not None]

    def to_dict(self):
        return {
            "x_field": self.x_field, "x_kind": self.x_kind, "x_values": self.x_values,
            "series": [s.to_dict() for s in self.series], "orientation": self.orientation,
            "y_fields": self.y_fields, "notes": self.notes, "dropped_rows": self.dropped_rows,
            "dropped_columns": self.dropped_columns,
        }


class AxisMappingError(ValueError):
    pass


# --------------------------------------------------------------------------- columns
def classify_columns(table: Table) -> List[ColumnInfo]:
    infos = []
    n = max(len(table.rows), 1)
    for name in table.columns:
        vals = table.column(name)
        present = [v for v in vals if v is not None and str(v).strip() not in ("", "nan")]
        if not present:
            infos.append(ColumnInfo(name, "empty", 0.0, 0.0, False, 0))
            continue
        body = [v for v in present if not is_total_label(v) and not is_missing_marker(v)]
        nums = [parse_number(v) for v in body]
        numeric_ratio = sum(x is not None for x in nums) / max(len(body), 1)
        uniq = len({str(v).strip().lower() for v in present})
        unique_ratio = uniq / max(len(present), 1)
        temporal_vals = sum(is_temporal_value(v) for v in body) / max(len(body), 1) >= 0.8
        role = "measure" if numeric_ratio >= 0.8 else "dimension"
        temporal = False
        if role == "dimension":
            temporal = temporal_vals
        elif temporal_vals and _TEMPORAL_NAME.search(name):
            role, temporal = "dimension", True  # e.g. Year column stored as integers
        if _ID_NAME.match(name):
            role = "id"
        elif role == "measure" and _looks_like_sequence(nums) and re.search(r"\bno\b|number|^s", name, re.I) \
                and not re.search(r"of|students|people", name, re.I):
            role = "id"
        elif role == "dimension" and uniq == 1 and len(present) >= 3:
            role = "constant"
        infos.append(ColumnInfo(name, role, numeric_ratio, unique_ratio, temporal, uniq))
    # A purely numeric table: promote a year-like first column to dimension.
    if not any(c.role == "dimension" for c in infos):
        for c in infos:
            vals = [v for v in table.column(c.name) if v is not None]
            if c.role == "measure" and vals and all(is_temporal_value(v) for v in vals):
                c.role, c.temporal = "dimension", True
                break
    return infos


def _looks_like_sequence(nums: List[Optional[float]]) -> bool:
    vals = [x for x in nums if x is not None]
    return len(vals) >= 3 and vals == [float(i) for i in range(int(vals[0]), int(vals[0]) + len(vals))] and vals[0] in (0.0, 1.0)


def _period_groups(measure_names: List[str]) -> Tuple["OrderedDict[str, Dict[str, str]]", List[str]]:
    """Group measure headers by the period they mention.

    Returns ``(groups, suffixes)`` where ``groups[period][suffix] = header``.
    """
    groups: "OrderedDict[str, Dict[str, str]]" = OrderedDict()
    suffixes: List[str] = []
    for h in measure_names:
        found = _PERIOD_IN_HEADER.findall(h)
        if len(found) != 1:
            continue
        period = re.sub(r"\s+", "", found[0]).replace("–", "-")
        rest = h.replace(found[0], " ")
        rest = re.sub(r"\(.*?\)", " ", rest)
        key = "".join(_norm_words(rest))[:3]
        groups.setdefault(period, {})
        if key not in groups[period]:
            groups[period][key] = h
        if key not in suffixes:
            suffixes.append(key)
    return groups, suffixes


def _match_dimension(term: str, dims: List[ColumnInfo]) -> Optional[ColumnInfo]:
    tw = set(_norm_words(term))
    best, best_score = None, 0.0
    for d in dims:
        dw = set(_norm_words(d.name))
        if not dw:
            continue
        score = len(tw & dw) / len(tw | dw)
        if score == 0 and any(a.startswith(b[:4]) or b.startswith(a[:4]) for a in tw for b in dw if len(a) > 3 and len(b) > 3):
            score = 0.3
        if score > best_score:
            best, best_score = d, score
    return best


def _label(v: Any) -> str:
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# --------------------------------------------------------------------------- main
def map_axes(table: Table, text: str = "", cues: Optional[TextCues] = None,
             pivot_min_periods: int = 5) -> AxisMapping:
    if not table.rows or not table.columns:
        raise AxisMappingError("the table is empty")
    cues = cues or read_cues(text)
    infos = classify_columns(table)
    by_role: Dict[str, List[ColumnInfo]] = {}
    for c in infos:
        by_role.setdefault(c.role, []).append(c)
    dims = by_role.get("dimension", [])
    measures = by_role.get("measure", [])
    dropped_cols = {k: [c.name for c in v] for k, v in by_role.items() if k in ("id", "constant", "empty")}
    notes: List[str] = []
    if dropped_cols.get("id"):
        notes.append(f"ignored identifier column(s): {', '.join(dropped_cols['id'])}")
    if dropped_cols.get("constant"):
        notes.append(f"ignored constant column(s): {', '.join(dropped_cols['constant'])}")
    if not measures:
        raise AxisMappingError("no numeric column found to plot on the Y axis")

    # drop aggregate rows
    keep_rows, dropped_rows = [], []
    dim_idx = [table.columns.index(d.name) for d in dims]
    for r in table.rows:
        labels = [r[i] for i in dim_idx if i < len(r)]
        if any(is_total_label(v) for v in labels) or (not dims and any(is_total_label(v) for v in r)):
            dropped_rows.append(" / ".join(_label(v) for v in labels if v is not None) or "total")
        else:
            keep_rows.append(r)
    if dropped_rows:
        notes.append(f"dropped aggregate row(s): {', '.join(dropped_rows[:3])}")
    if not keep_rows:
        raise AxisMappingError("only aggregate rows found")
    # Measures whose header is itself an aggregate ("Total") are dropped when other measures exist
    agg_measures = [m for m in measures if _TOTAL_HEADER.match(m.name) and len(measures) > 1]
    if agg_measures:
        measures = [m for m in measures if m not in agg_measures]
        notes.append(f"ignored aggregate column(s): {', '.join(m.name for m in agg_measures)}")
    t = Table(table.columns, keep_rows, table.title)

    temporal_dims = [d for d in dims if d.temporal]
    cat_dims = [d for d in dims if not d.temporal]
    groups, suffixes = _period_groups([m.name for m in measures])
    n_periods = len(groups)
    wise_temporal = cues.wise_is_temporal

    want_pivot = (n_periods >= 2 and not temporal_dims and
                  (wise_temporal is True or (wise_temporal is None and n_periods >= pivot_min_periods)))
    if want_pivot:
        return _pivot(t, groups, suffixes, cat_dims, notes, dropped_rows, dropped_cols)

    # ---------------------------------------------------------------- long format
    x: Optional[ColumnInfo] = None
    if cues.primary_wise and dims:
        if wise_temporal and temporal_dims:
            x = temporal_dims[0]
            notes.append(f"text says '{cues.primary_wise}-wise' -> time on X")
        elif not wise_temporal:
            x = _match_dimension(cues.primary_wise, cat_dims or dims)
            if x:
                notes.append(f"text says '{cues.primary_wise}-wise' -> '{x.name}' on X")
    if x is None and temporal_dims and (cues.trend or cues.has_range) and temporal_dims[0].n_unique >= 3:
        x = temporal_dims[0]
        notes.append("text describes a change over time -> time on X")
    if x is None and dims:
        # most granular dimension; prefer time when equally granular
        x = sorted(dims, key=lambda d: (d.n_unique, d.temporal), reverse=True)[0]
    if x is None:
        notes.append("no label column found; using row numbers on X")
        x_values = [str(i + 1) for i in range(len(t.rows))]
        series = [Series(m.name, t.numeric_column(m.name)) for m in measures]
        return AxisMapping("row", "index", x_values, series, "long", [m.name for m in measures], notes,
                           dropped_rows, dropped_cols)

    # second dimension with few values -> split into series
    others = [d for d in dims if d is not x and d.n_unique <= 8 and d.n_unique < x.n_unique]
    x_vals_raw = t.column(x.name)
    if others and len(set(map(_label, x_vals_raw))) < len(x_vals_raw):
        split = others[0]
        measure = measures[0]
        order: "OrderedDict[str, None]" = OrderedDict((_label(v), None) for v in x_vals_raw)
        split_vals: "OrderedDict[str, None]" = OrderedDict((_label(v), None) for v in t.column(split.name))
        grid: Dict[Tuple[str, str], Optional[float]] = {}
        for xv, sv, mv in zip(x_vals_raw, t.column(split.name), t.numeric_column(measure.name)):
            grid[(_label(xv), _label(sv))] = mv
        series = [Series(f"{measure.name} ({sv})", [grid.get((xv, sv)) for xv in order]) for sv in split_vals]
        notes.append(f"'{split.name}' has {split.n_unique} values -> one series per value of '{measure.name}'")
        return AxisMapping(x.name, "temporal" if x.temporal else "categorical", list(order), series, "split",
                           [measure.name], notes, dropped_rows, dropped_cols, [m.name for m in measures])

    measures_sorted = sorted(measures, key=lambda m: bool(_PERCENT_NAME.search(m.name)))
    series = [Series(m.name, t.numeric_column(m.name)) for m in measures_sorted]
    return AxisMapping(x.name, "temporal" if x.temporal else "categorical", [_label(v) for v in x_vals_raw],
                       series, "long", [m.name for m in measures_sorted], notes, dropped_rows, dropped_cols)


def _pivot(t: Table, groups, suffixes, cat_dims, notes, dropped_rows, dropped_cols) -> AxisMapping:
    measure_key = suffixes[0] if suffixes else ""
    periods = [p for p, g in groups.items() if measure_key in g]
    headers = [groups[p][measure_key] for p in periods]
    entity = sorted(cat_dims, key=lambda d: d.n_unique, reverse=True)[0] if cat_dims else None
    series = []
    for i, r in enumerate(t.rows):
        rec = dict(zip(t.columns, r))
        name = _label(rec.get(entity.name)) if entity else f"Row {i + 1}"
        series.append(Series(name, [parse_number(rec.get(h)) for h in headers]))
    notes.append(f"{len(periods)} period columns found -> pivoted so time runs along X"
                 + (f" and each '{entity.name}' is a series" if entity else ""))
    if len(suffixes) > 1:
        notes.append(f"each period has several measures; plotting the first ({headers[0]!r} etc.)")
    return AxisMapping("Period", "temporal", periods, series, "pivoted", headers, notes, dropped_rows, dropped_cols)
