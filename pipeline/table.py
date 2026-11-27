"""A small, dependency-free table type plus converters from the many shapes
an LLM (or a user) might hand us: list of records, column dict, header +
rows, ``{label: value}`` maps, CSV / TSV / Markdown text."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .numbers import parse_number


@dataclass
class Table:
    columns: List[str]
    rows: List[List[Any]]
    title: str = ""
    meta: Dict[str, Any] = field(default_factory=dict)

    # ------------------------------------------------------------------ helpers
    def column(self, name: str) -> List[Any]:
        i = self.columns.index(name)
        return [r[i] if i < len(r) else None for r in self.rows]

    def numeric_column(self, name: str) -> List[Optional[float]]:
        return [parse_number(v) for v in self.column(name)]

    def records(self) -> List[Dict[str, Any]]:
        return [{c: (r[i] if i < len(r) else None) for i, c in enumerate(self.columns)} for r in self.rows]

    def to_dict(self) -> Dict[str, Any]:
        return {"title": self.title, "columns": list(self.columns), "rows": [list(r) for r in self.rows]}

    def __len__(self) -> int:  # number of rows
        return len(self.rows)


class TableError(ValueError):
    pass


def _clean_header(h: Any) -> str:
    s = str(h).strip()
    return re.sub(r"\s+", " ", s) or "column"


def _dedupe(headers: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    out = []
    for h in headers:
        if h in seen:
            seen[h] += 1
            out.append(f"{h} ({seen[h]})")
        else:
            seen[h] = 0
            out.append(h)
    return out


def _flatten_nested_records(records: List[dict]) -> List[dict]:
    """``[{"product": "A", "sales": [{"month": "Jan", "units": 3}]}]`` -> long rows."""
    if not any(isinstance(v, list) and v and isinstance(v[0], dict) for r in records for v in r.values()):
        return records
    flat = []
    for r in records:
        base = {k: v for k, v in r.items() if not isinstance(v, (list, dict))}
        nested = [v for v in r.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        if not nested:
            flat.append(base)
            continue
        for sub in nested[0]:
            flat.append({**base, **{k: v for k, v in sub.items() if not isinstance(v, (list, dict))}})
    return flat


def from_records(records: List[dict], title: str = "") -> Table:
    records = [r for r in records if isinstance(r, dict)]
    if not records:
        raise TableError("no records")
    records = _flatten_nested_records(records)
    columns: List[str] = []
    for r in records:
        for k in r.keys():
            if k not in columns:
                columns.append(k)
    rows = [[r.get(c) for c in columns] for r in records]
    return Table(_dedupe([_clean_header(c) for c in columns]), rows, title)


def normalize(obj: Any, title: str = "") -> Table:
    """Convert any reasonable JSON-ish structure into a :class:`Table`."""
    if isinstance(obj, Table):
        return obj
    if isinstance(obj, list):
        if not obj:
            raise TableError("empty table")
        if all(isinstance(r, dict) for r in obj):
            return from_records(obj, title)
        if all(isinstance(r, (list, tuple)) for r in obj):
            header, *body = obj
            if not body:
                raise TableError("table has a header but no rows")
            if all(isinstance(h, str) for h in header):
                return Table(_dedupe([_clean_header(h) for h in header]), [list(r) for r in body], title)
            cols = [f"column {i + 1}" for i in range(len(header))]
            return Table(cols, [list(r) for r in obj], title)
        raise TableError("list items must all be objects or all be rows")
    if isinstance(obj, dict):
        title = str(obj.get("title") or title or "")
        cols = obj.get("columns") or obj.get("headers") or obj.get("header")
        rows = obj.get("rows") or obj.get("data") or obj.get("values")
        if isinstance(cols, list) and isinstance(rows, list):
            if rows and all(isinstance(r, dict) for r in rows):
                t = from_records(rows, title)
            else:
                t = Table(_dedupe([_clean_header(c) for c in cols]), [list(r) for r in rows], title)
            for key in ("x_label", "y_label", "unit"):
                if obj.get(key):
                    t.meta[key] = obj[key]
            return t
        # single wrapped list: {"table": [...]} / {"data": [...]}
        lists = [v for v in obj.values() if isinstance(v, list)]
        if len(lists) == 1 and lists[0] and isinstance(lists[0][0], dict):
            return from_records(lists[0], title)
        # column-oriented: {"Year": [...], "Yield": [...]}
        if obj and all(isinstance(v, list) for v in obj.values()):
            lengths = {len(v) for v in obj.values()}
            if len(lengths) == 1:
                cols = list(obj.keys())
                n = lengths.pop()
                return Table(_dedupe([_clean_header(c) for c in cols]),
                             [[obj[c][i] for c in cols] for i in range(n)], title)
        # mapping label -> number: {"Python": 35, "Java": 25}
        scalar_items = [(k, v) for k, v in obj.items() if k not in ("title",)]
        if scalar_items and all(parse_number(v) is not None for _, v in scalar_items):
            return Table(["Category", "Value"], [[k, v] for k, v in scalar_items], title)
        # a single record
        if scalar_items and all(not isinstance(v, (list, dict)) for _, v in scalar_items):
            return from_records([obj], title)
    raise TableError(f"cannot interpret {type(obj).__name__} as a table")


_MD_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


def parse_delimited_text(text: str) -> Optional[Table]:
    """Parse a pasted Markdown / CSV / TSV table. Returns ``None`` if the text
    does not look like a table (so callers can fall back to prose extraction)."""
    lines = [ln for ln in text.strip().splitlines() if ln.strip()]
    if len(lines) < 2:
        return None
    if sum(1 for ln in lines if ln.count("|") >= 2) >= 2:
        rows = []
        for ln in lines:
            if _MD_SEP.match(ln):
                continue
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            rows.append(cells)
        if len(rows) >= 2 and len({len(r) for r in rows}) == 1:
            return Table(_dedupe([_clean_header(h) for h in rows[0]]), rows[1:])
        return None
    for delim in ("\t", ",", ";"):
        if all(delim in ln for ln in lines):
            try:
                rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
            except csv.Error:
                continue
            widths = {len(r) for r in rows}
            if len(widths) == 1 and widths.pop() >= 2:
                header = rows[0]
                # A header row should be mostly non-numeric.
                if sum(parse_number(h) is None for h in header) >= len(header) / 2:
                    return Table(_dedupe([_clean_header(h) for h in header]), rows[1:])
    return None
