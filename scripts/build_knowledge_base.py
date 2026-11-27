"""Build the retrieval knowledge base from the curated OGD spreadsheet.

    python scripts/build_knowledge_base.py

Reads ``data/raw/ogd_dataset.xlsx`` (49 rows hand-collected from
data.gov.in: description, table as JSON, chart type, axis labels, scale),
repairs damaged JSON cells, attaches the hand-made gold X-axis annotation and
writes ``data/knowledge_base/ogd_examples.json``.

To extend the knowledge base, add rows to the spreadsheet (same columns) and
re-run this script.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.jsonutil import lenient_loads  # noqa: E402
from pipeline.table import TableError, normalize  # noqa: E402


def _clean(obj):
    """Replace NaN/inf (allowed by Python's json, not by JSON) with null."""
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    return obj


def main() -> int:
    try:
        import openpyxl
    except ImportError:
        print("openpyxl is required: pip install openpyxl")
        return 1
    src = ROOT / "data" / "raw" / "ogd_dataset.xlsx"
    gold = json.loads((ROOT / "data" / "annotations" / "ogd_axis_gold.json").read_text(encoding="utf-8"))
    ws = openpyxl.load_workbook(src, read_only=True).active
    rows = list(ws.iter_rows(values_only=True))
    header = [str(h).strip() if h else "" for h in rows[0]]
    col = {name: header.index(name) for name in header if name}
    table_col = col.get("JSON", col.get("Table"))
    examples, skipped = [], []
    for i, r in enumerate(rows[1:]):
        if not any(r):
            continue
        desc = (r[col["Description"]] or "").strip()
        raw = r[table_col]
        chart = str(r[col["Visualisation Type"]] or "").strip().lower()
        try:
            value, repairs = lenient_loads(raw)
            table = normalize(value)
        except (ValueError, TableError) as exc:
            skipped.append({"row": i, "reason": str(exc)})
            continue
        examples.append({
            "id": f"ogd-{i:02d}",
            "row": i,
            "source": "data.gov.in (Open Government Data Platform India)",
            "description": desc,
            "chart_type": chart,
            "x_axis_label": str(r[col["X-Axis Label"]] or "").strip(),
            "y_axis_label": str(r[col["Y-Axis Label"]] or "").strip(),
            "scale": str(r[col["Scale"]] or "").strip(),
            "gold_x": gold["gold_x"].get(str(i)),
            "annotation_note": gold["notes"].get(str(i), ""),
            "json_repairs": repairs,
            "table": _clean(table.to_dict()),
        })
    out = ROOT / "data" / "knowledge_base" / "ogd_examples.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"examples": examples, "skipped": skipped}, indent=1, ensure_ascii=False,
                              allow_nan=False, default=str), encoding="utf-8")
    repaired = sum(1 for e in examples if e["json_repairs"])
    print(f"wrote {len(examples)} examples ({repaired} with repaired JSON, {len(skipped)} skipped) -> {out}")
    for s in skipped:
        print("  skipped row", s["row"], "-", s["reason"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
