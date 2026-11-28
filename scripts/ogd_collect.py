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
# "All" is the sector tag on ~30,000 small Rajya Sabha question-answer tables ("Year-wise ...",
# "State-wise ..."), the same kind of tables as the original 49-row dataset, so it gets a larger quota.
DEFAULT_SECTORS = [
    "All", "Agriculture", "Health and Family welfare", "Education", "Finance", "Transport", "Power",
    "Environment and Forest", "Rural Development", "Home Affairs and Enforcement", "Labour and Employment",
    "Water Resources", "Industries", "Commerce", "Tourism", "Science and Technology", "Telecommunications",
    "Judiciary", "Food and Public Distribution", "Housing", "Census and Surveys",
]
PERIOD_OPTION = "__period_columns__"
OUT_DIR = ROOT / "data" / "labeling"


def slug(name: Optional[str]) -> str:
    """How the OGD API turns a column name into a record key ("S No. " -> "s_no_")."""
    return re.sub(r"[^a-z0-9]+", "_", (name or "").lower())


def field_name(f: Dict[str, Any]) -> str:
    """Some resources have columns with a null name; fall back to the id, then a placeholder."""
    return str(f.get("name") or f.get("id") or "column").strip()


def load_env_key() -> Optional[str]:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("OGD_API_KEY="):
                value = re.split(r"\s+#", line.split("=", 1)[1], maxsplit=1)[0]
                return value.strip().strip('"').strip("'")
    return os.getenv("OGD_API_KEY")


HEADERS = {
    # The API answers browsers promptly but often stalls on the default "Python-urllib" agent.
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36 TextToARVR-dataset-collector/1.1",
    "Accept": "application/json",
}


class OGDClient:
    def __init__(self, key: str, pause: float = 0.5, retries: int = 5, timeout: float = 120):
        self.key, self.pause, self.retries, self.timeout = key, pause, retries, timeout

    def get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        q = {"api-key": self.key, "format": "json", **params}
        url = f"{API}{path}?{urllib.parse.urlencode(q)}"
        last = None
        for attempt in range(self.retries):
            try:
                req = urllib.request.Request(url, headers=HEADERS)
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = json.loads(r.read().decode("utf-8"))
                time.sleep(self.pause)
                if isinstance(data, dict) and str(data.get("status", "ok")).lower() == "error":
                    raise ValueError(str(data.get("message", "API error")))
                return data
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code in (401, 403):
                    raise RuntimeError("the API rejected the key (HTTP %d) - check OGD_API_KEY in .env" % exc.code)
                wait = 5 * 2 ** attempt
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                last = exc
                wait = 5 * 2 ** attempt
            print(f"   ...{path.split('?')[0]} attempt {attempt + 1}/{self.retries} failed "
                  f"({str(last).replace(self.key, '***')[:80]}); retrying in {wait}s", flush=True)
            time.sleep(wait)
        raise RuntimeError(f"OGD API failed for {path}: {str(last).replace(self.key, '***')}")

    def list_resources(self, sector: str, offset: int, limit: int = 50) -> Dict[str, Any]:
        return self.get("/lists", {"offset": offset, "limit": limit, "filters[source]": "data.gov.in",
                                   "filters[sector]": sector, "filters[visualizable]": 1})

    def resource(self, index_name: str, limit: int = 41) -> Dict[str, Any]:
        return self.get(f"/resource/{index_name}", {"offset": 0, "limit": limit})


# ----------------------------------------------------------------------------- filtering
def usable_fields(meta: Dict[str, Any]) -> List[Dict[str, str]]:
    return [f for f in (meta.get("field") or []) if isinstance(f, dict)
            and (f.get("id") or slug(f.get("name"))) != "document_id"]


def looks_chartable(meta: Dict[str, Any]) -> bool:
    fields = usable_fields(meta)
    if not 2 <= len(fields) <= 15:
        return False
    title = (meta.get("title") or "").lower()
    if re.search(r"\b(district|village|block|tehsil|mandal|pin ?code|list of|address|contact|directory)\b", title):
        return False  # usually hundreds of rows or not numeric
    if re.search(r"daily market prices|variety-wise|market-wise|arrival", title):
        return False  # thousands of near-identical mandi price listings
    return True


def title_template(title: str) -> str:
    """'Variety-wise Daily Market Prices of Ghee 2023' and '... of Plum 2023' share one template."""
    t = re.sub(r"\d+", "#", (title or "").lower()).strip()
    return t[:60]


MAX_PER_TEMPLATE = 2

# --time-series mode: titles that usually mean one row per year/month/quarter.
TS_TITLE = re.compile(r"year-?\s?wise|month-?\s?wise|quarter-?\s?wise|annual|trend|growth|since \d{4}|from \d{4}"
                      r"|\d{4}(-\d{2,4})?\s*(to|-|–)\s*\d{4}|upto|up to|\d{4}-\d{2}\s*(to|-)\s*\d{4}", re.I)
TS_EXCLUDE = re.compile(r"state\s*/?\s*(ut)?[- ]?wise|states?/uts?-wise|ut-wise|country-wise|district", re.I)


def is_time_series(table: Dict[str, Any]) -> bool:
    """True when the table runs over time: some column holds >= 4 periods (and >= 80% of its non-total
    cells are periods), or >= 4 column headers are periods with at most 3 data rows (a wide year-wise
    table such as one "All India" row per measure).  Wide tables with one row per state are not
    counted: their X axis is the state."""
    from pipeline.profile import is_temporal_value, is_total_label
    cols, rows = table["columns"], table["rows"]
    data_rows = [r for r in rows if not any(is_total_label(v) for v in r)]
    if sum(is_temporal_value(c) for c in cols) >= 4 and len(data_rows) <= 3:
        return True
    for i in range(len(cols)):
        vals = [r[i] for r in rows if i < len(r) and r[i] not in (None, "") and not is_total_label(r[i])]
        hits = sum(is_temporal_value(v) for v in vals)
        if hits >= 4 and hits >= 0.8 * len(vals):
            return True
    return False


def to_table(resp: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Turn an /resource response into {columns, rows}; None when unsuitable."""
    fields = usable_fields(resp)
    records = resp.get("records") or []
    total = int(resp.get("total") or len(records))
    if not records or total > 40 or len(records) < 3:
        return None
    cols = [(f.get("id") or slug(field_name(f)), field_name(f), f.get("type", "")) for f in fields]
    rows = [[rec.get(fid) for fid, _, _ in cols] for rec in records]
    numeric = [i for i, (_, _, t) in enumerate(cols) if t in ("double", "integer", "long", "float")]
    if not numeric:
        from pipeline.numbers import parse_number
        numeric = [i for i in range(len(cols)) if sum(parse_number(r[i]) is not None for r in rows) >= 0.8 * len(rows)]
    if not numeric:
        return None
    table = {"columns": [name for _, name, _ in cols], "rows": rows}
    return table if has_data(table) else None


def has_data(table: Dict[str, Any]) -> bool:
    """Reject tables the API lists but that hold no numbers (many cells are just "NA")."""
    from pipeline.numbers import parse_number
    rows = [r for r in table["rows"]
            if not any(isinstance(v, str) and re.match(r"^\s*(grand\s+)?total", v, re.I) for v in r)]
    cells = [v for r in rows for v in r[1:]]
    return len(rows) >= 3 and bool(cells) and sum(parse_number(v) is not None for v in cells) / len(cells) >= 0.5


def collect(client: OGDClient, sectors: Iterable[str], per_sector: int, pages: int, seed: int,
            all_multiplier: int = 1, existing: Optional[List[Dict[str, Any]]] = None,
            on_progress=None, time_series: bool = False) -> List[Dict[str, Any]]:
    """Collect tables sector by sector.  ``existing`` lets a stopped run resume; a sector that keeps
    failing is skipped (reported at the end) instead of stopping the whole run.

    ``time_series=True`` collects an extra pool of tables that run over time (the knowledge base is
    otherwise dominated by state-wise bar-chart tables); its quota is counted separately."""
    pool = "time-series" if time_series else "general"
    rng = random.Random(seed)
    out: List[Dict[str, Any]] = list(existing or [])
    seen = {c["resource_id"] for c in out}
    templates: Dict[str, int] = {}
    for c in out:
        templates[title_template(c["title"])] = templates.get(title_template(c["title"]), 0) + 1
    failed: List[str] = []
    page_size = 50
    for sector in sectors:
        quota = per_sector * (all_multiplier if sector == "All" else 1)
        done_here = sum(1 for c in out if c.get("sector") == sector and c.get("pool", "general") == pool)
        if done_here >= quota:
            print(f"[{sector}] already have {done_here} - skipping", flush=True)
            continue
        try:
            total = int(client.list_resources(sector, 0, limit=1).get("total") or 0)
        except RuntimeError as exc:
            print(f"[{sector}] SKIPPED: {exc}", flush=True)
            failed.append(sector)
            continue
        print(f"[{sector}] {total} visualizable resources", flush=True)
        if not total:
            continue
        n_pages = pages * (all_multiplier if sector == "All" else 1) * 2  # pages of 50
        offsets = sorted(rng.sample(range(0, total, page_size), min(n_pages, (total + page_size - 1) // page_size)))
        got = done_here
        for off in offsets:
            if got >= quota:
                break
            try:
                listing = client.list_resources(sector, off, limit=page_size).get("records", [])
            except RuntimeError as exc:
                print(f"   page skipped: {exc}", flush=True)
                continue
            for meta in listing:
                if got >= quota:
                    break
                rid = meta.get("index_name")
                if not rid or rid in seen or not looks_chartable(meta):
                    continue
                if time_series and (not TS_TITLE.search(meta.get("title") or "")
                                    or TS_EXCLUDE.search(meta.get("title") or "")):
                    continue
                tpl = title_template(meta.get("title", ""))
                if templates.get(tpl, 0) >= MAX_PER_TEMPLATE:
                    continue
                seen.add(rid)
                try:
                    table = to_table(client.resource(rid))
                except RuntimeError as exc:
                    print("   skip:", exc)
                    continue
                if table is None or (time_series and not is_time_series(table)):
                    continue
                templates[tpl] = templates.get(tpl, 0) + 1
                out.append({"id": f"api-{rid}", "resource_id": rid, "sector": sector,
                            "title": (meta.get("title") or "").strip(), "description": (meta.get("desc") or "").strip(),
                            "org": meta.get("org"), "api_url": f"{API}/resource/{rid}", "table": table,
                            "pool": pool})
                got += 1
                print(f"   + [{len(out)}] {out[-1]['title'][:90]}", flush=True)
                if on_progress:
                    on_progress(out)
        print(f"   kept {got}", flush=True)
    if failed:
        print(f"\nSectors skipped after repeated failures: {', '.join(failed)} "
              f"(run the same command again later to fill them in)", flush=True)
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
    ap.add_argument("--all-sector-multiplier", type=int, default=4,
                    help='quota multiplier for the "All" (Rajya Sabha) sector')
    ap.add_argument("--pages", type=int, default=4, help="how much of each sector to scan (each unit = 100 resources)")
    ap.add_argument("--sectors", nargs="*", default=DEFAULT_SECTORS)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--fresh", action="store_true", help="ignore previously collected tables and start over")
    ap.add_argument("--time-series", action="store_true",
                    help="add an extra pool of tables that run over time (year-/month-wise); "
                         "existing tables are kept")
    args = ap.parse_args()
    key = args.api_key or load_env_key()
    if not key:
        print("No API key. Add OGD_API_KEY=... to .env (get one free at data.gov.in -> My Account).")
        return 2
    if key == SAMPLE_KEY:
        print("Warning: the public sample key returns at most 10 rows per table; use your own key.")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cand_path = OUT_DIR / "candidates.json"
    existing: List[Dict[str, Any]] = []
    if cand_path.exists() and not args.fresh:
        existing = json.loads(cand_path.read_text(encoding="utf-8"))
        before = len(existing)
        kept, per_tpl = [], {}
        for c in existing:
            tpl = title_template(c["title"])
            if has_data(c["table"]) and looks_chartable({"title": c["title"], "field": [{"name": x} for x in c["table"]["columns"]]}) \
                    and per_tpl.get(tpl, 0) < MAX_PER_TEMPLATE:
                per_tpl[tpl] = per_tpl.get(tpl, 0) + 1
                kept.append(c)
        existing = kept
        print(f"Resuming: {len(existing)} tables already collected"
              + (f" ({before - len(existing)} empty or duplicate ones dropped, their quota will be refilled)"
                 if before > len(existing) else "")
              + " (use --fresh to start over)")

    def save(items: List[Dict[str, Any]]) -> None:
        tmp = cand_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(cand_path)

    items: List[Dict[str, Any]] = existing
    try:
        items = collect(OGDClient(key), args.sectors, args.per_sector, args.pages, args.seed,
                        args.all_sector_multiplier, existing=existing, on_progress=save,
                        time_series=args.time_series)
    except KeyboardInterrupt:
        print("\nStopped - progress is saved; run the same command again to continue.")
        items = json.loads(cand_path.read_text(encoding="utf-8")) if cand_path.exists() else existing
    if not items:
        print("Nothing collected.")
        return 1
    save(items)
    xlsx = OUT_DIR / "to_label.xlsx"
    write_sheet(items, xlsx)
    by_sector: Dict[str, int] = {}
    for it in items:
        by_sector[it["sector"]] = by_sector.get(it["sector"], 0) + 1
    n_ts = sum(is_time_series(it["table"]) for it in items)
    print(f"\n{len(items)} tables from {len(by_sector)} sectors -> {xlsx}")
    print(f"{n_ts} of them run over time (line-chart candidates), {len(items) - n_ts} do not")
    print("Done. Next: label the tables (data/labeling/to_label.xlsx with two annotators -> "
          "scripts/ogd_import_labels.py, or data/labeling/annotations.json -> scripts/ogd_apply_annotations.py).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
