"""Collect candidate tables from the Open Government Data (OGD) Platform API.

    python scripts/ogd_collect.py --per-sector 20

Needs your own free API key from data.gov.in (sign in -> My Account -> API key),
put in .env as OGD_API_KEY=... or passed with --api-key.  The public sample key
only returns 10 rows per request, so tables would be cut short.

What it does
  1. Lists "visualizable" resources published on data.gov.in, sector by sector.
  2. Keeps small, chartable tables (2-15 columns, <= 40 rows, at least one
     numeric column).
  3. Writes data/labeling/to_label.xlsx for TWO people to label independently
     (bar or line, and which column goes on the X axis).

The script never labels anything itself: the labels must come from people,
otherwise the evaluation would be grading its own rules.  After labelling, run
scripts/ogd_import_labels.py.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

API = "https://api.data.gov.in"
SAMPLE_KEY = "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"  # public demo key from data.gov.in docs
DEFAULT_SECTORS = [
    "Agriculture", "Health and Family welfare", "Education", "Finance", "Transport", "Power",
    "Environment and Forest", "Rural Development", "Home Affairs and Enforcement", "Labour and Employment",
    "Water Resources", "Industries", "Commerce", "Tourism", "Science and Technology", "Telecommunications",
    "Judiciary", "Food and Public Distribution", "Housing", "Census and Surveys",
]
PERIOD_OPTION = "__period_columns__"
OUT_DIR = ROOT / "data" / "labeling"


def slug(name: str) -> str:
    """How the OGD API turns a column name into a record key ("S No. " -> "s_no_")."""
    return re.sub(r"[^a-z0-9]+", "_", name.lower())


def load_env_key() -> Optional[str]:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("OGD_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.getenv("OGD_API_KEY")


class OGDClient:
    def __init__(self, key: str, pause: float = 0.6, retries: int = 3):
        self.key, self.pause, self.retries = key, pause, retries

    def get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        q = {"api-key": self.key, "format": "json", **params}
        url = f"{API}{path}?{urllib.parse.urlencode(q)}"
        last = None
        for attempt in range(self.retries):
            try:
                with urllib.request.urlopen(url, timeout=60) as r:
                    data = json.loads(r.read().decode("utf-8"))
                time.sleep(self.pause)
                return data
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                last = exc
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"OGD API failed for {path}: {str(last).replace(self.key, '***')}")

    def list_resources(self, sector: str, offset: int, limit: int = 100) -> Dict[str, Any]:
        return self.get("/lists", {"offset": offset, "limit": limit, "filters[source]": "data.gov.in",
                                   "filters[sector]": sector, "filters[visualizable]": 1})

    def resource(self, index_name: str, limit: int = 100) -> Dict[str, Any]:
        return self.get(f"/resource/{index_name}", {"offset": 0, "limit": limit})


# ----------------------------------------------------------------------------- filtering
def usable_fields(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    return [f for f in meta.get("field", []) if f.get("id", slug(f.get("name", ""))) != "document_id"]


def looks_chartable(meta: Dict[str, Any]) -> bool:
    fields = usable_fields(meta)
    if not 2 <= len(fields) <= 15:
        return False
    title = (meta.get("title") or "").lower()
    if re.search(r"\b(district|village|block|tehsil|mandal|pin ?code|list of|address|contact|directory)\b", title):
        return False  # usually hundreds of rows or not numeric
    return True


def to_table(resp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Turn an /resource response into {columns, rows}; None when unsuitable."""
    fields = usable_fields(resp)
    records = resp.get("records") or []
    total = int(resp.get("total") or len(records))
    if not records or total > 40 or len(records) < 3:
        return None
    cols = [(f.get("id") or slug(f["name"]), f["name"].strip(), f.get("type", "")) for f in fields]
    rows = [[rec.get(fid) for fid, _, _ in cols] for rec in records]
    numeric = [i for i, (_, _, t) in enumerate(cols) if t in ("double", "integer", "long", "float")]
    if not numeric:
        from pipeline.numbers import parse_number
        numeric = [i for i in range(len(cols)) if sum(parse_number(r[i]) is not None for r in rows) >= 0.8 * len(rows)]
    if not numeric:
        return None
    return {"columns": [name for _, name, _ in cols], "rows": rows}


def collect(client: OGDClient, sectors: Iterable[str], per_sector: int, pages: int, seed: int) -> List[Dict[str, Any]]:
    rng = random.Random(seed)
    out: List[Dict[str, Any]] = []
    seen = set()
    for sector in sectors:
        first = client.list_resources(sector, 0, limit=1)
        total = int(first.get("total") or 0)
        print(f"[{sector}] {total} visualizable resources", flush=True)
        if not total:
            continue
        offsets = sorted(rng.sample(range(0, total, 100), min(pages, (total + 99) // 100)))
        got = 0
        for off in offsets:
            if got >= per_sector:
                break
            for meta in client.list_resources(sector, off).get("records", []):
                if got >= per_sector:
                    break
                rid = meta.get("index_name")
                if not rid or rid in seen or not looks_chartable(meta):
                    continue
                seen.add(rid)
                try:
                    table = to_table(client.resource(rid))
                except RuntimeError as exc:
                    print("   skip:", exc)
                    continue
                if table is None:
                    continue
                out.append({"id": f"api-{rid}", "resource_id": rid, "sector": sector,
                            "title": (meta.get("title") or "").strip(), "description": (meta.get("desc") or "").strip(),
                            "org": meta.get("org"), "api_url": f"{API}/resource/{rid}", "table": table})
                got += 1
                print(f"   + {out[-1]['title'][:90]}", flush=True)
        print(f"   kept {got}", flush=True)
    return out


# ----------------------------------------------------------------------------- labelling sheet
INSTRUCTIONS = [
    "Two people label every row INDEPENDENTLY (do not look at each other's answers).",
    "Person A fills the columns chart_A and x_A; person B fills chart_B and x_B.",
    "chart: the chart YOU would publish for this table - 'bar' or 'line'. Use 'skip' if neither fits.",
    "  - line: values change over an ordered axis (years, months, dates) and the trend matters.",
    "  - bar : comparing categories (states, crops, departments...), or a few periods compared side by side.",
    "x: the exact column name that should run along the X axis (copy it from the 'columns' cell).",
    f"  If the years/periods are spread across several column headers (2019-20, 2020-21, ...), write {PERIOD_OPTION}.",
    "Use the title, description and preview. Open api_url (add &api-key=YOUR_KEY) to see all rows if needed.",
    "Then run:  python scripts/ogd_import_labels.py",
]


def write_sheet(items: List[Dict[str, Any]], path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "label"
    headers = ["id", "sector", "title", "description", "columns", "preview (first 8 rows)",
               "chart_A", "x_A", "chart_B", "x_B", "notes", "api_url", "table_json"]
    ws.append(headers)
    for it in items:
        t = it["table"]
        preview = "\n".join(" | ".join(str(v) for v in r) for r in t["rows"][:8])
        ws.append([it["id"], it["sector"], it["title"], it["description"], " || ".join(t["columns"]), preview,
                   "", "", "", "", "", it["api_url"], json.dumps(t, ensure_ascii=False)])
    for c in ws[1]:
        c.font = Font(bold=True)
    for col in "GHIJ":
        ws[f"{col}1"].fill = PatternFill("solid", fgColor="FFF2CC")
    widths = {"A": 18, "B": 16, "C": 50, "D": 50, "E": 50, "F": 60, "G": 9, "H": 24, "I": 9, "J": 24, "K": 24, "L": 30, "M": 12}
    for k, w in widths.items():
        ws.column_dimensions[k].width = w
    for row in ws.iter_rows(min_row=2):
        for c in row[:6]:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    dv = DataValidation(type="list", formula1='"bar,line,skip"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"G2:G{len(items) + 1}")
    dv.add(f"I2:I{len(items) + 1}")
    ws.freeze_panes = "G2"
    info = wb.create_sheet("instructions")
    for line in INSTRUCTIONS:
        info.append([line])
    info.column_dimensions["A"].width = 120
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--per-sector", type=int, default=20)
    ap.add_argument("--pages", type=int, default=4, help="list pages (100 resources each) sampled per sector")
    ap.add_argument("--sectors", nargs="*", default=DEFAULT_SECTORS)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    key = args.api_key or load_env_key()
    if not key:
        print("No API key. Add OGD_API_KEY=... to .env (get one free at data.gov.in -> My Account).")
        return 2
    if key == SAMPLE_KEY:
        print("Warning: the public sample key returns at most 10 rows per table; use your own key.")
    items = collect(OGDClient(key), args.sectors, args.per_sector, args.pages, args.seed)
    if not items:
        print("Nothing collected.")
        return 1
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "candidates.json").write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
    xlsx = OUT_DIR / "to_label.xlsx"
    write_sheet(items, xlsx)
    by_sector: Dict[str, int] = {}
    for it in items:
        by_sector[it["sector"]] = by_sector.get(it["sector"], 0) + 1
    print(f"\n{len(items)} tables from {len(by_sector)} sectors -> {xlsx}")
    print("Next: two people label it independently, then run  python scripts/ogd_import_labels.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
