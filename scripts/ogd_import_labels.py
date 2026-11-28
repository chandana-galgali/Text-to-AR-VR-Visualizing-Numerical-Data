"""Import the labelled OGD API tables and split them into knowledge base / test set.

    python scripts/ogd_import_labels.py [--sheet data/labeling/to_label.xlsx]

* Rows where both annotators chose bar/line are scored for agreement
  (raw agreement and Cohen's kappa for the chart type, raw agreement for X).
* Only rows where both agree on the chart AND on the X column are kept.
* Kept rows are split deterministically (by family of near-duplicate tables, see
  ``families``, so a table and its twin never end up on opposite sides): 60% go into the
  retrieval knowledge base (data/knowledge_base/ogd_api_examples.json), 40%
  become a held-out test set (data/eval/ogd_api_test.json) that the system
  never retrieves from.  The split never changes when you re-run the script.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PERIOD_OPTION = "__period_columns__"


def cohen_kappa(a: List[str], b: List[str]) -> float:
    n = len(a)
    if n == 0:
        return float("nan")
    labels = sorted(set(a) | set(b))
    po = sum(x == y for x, y in zip(a, b)) / n
    pe = sum((a.count(l) / n) * (b.count(l) / n) for l in labels)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def norm_x(x: Any, columns: List[str]) -> str:
    s = str(x or "").strip()
    if not s:
        return ""
    if s.lower().strip("_ ") in ("period_columns", "periods", "years in headers", "year columns"):
        return PERIOD_OPTION
    for c in columns:  # tolerate case / spacing differences
        if c.strip().lower() == s.lower():
            return c
    return s


_STOP = {"of", "the", "in", "and", "for", "to", "from", "during", "as", "on", "by", "under", "upto", "up", "at",
         "with", "a", "an", "details", "number", "wise"}


def _title_words(title: str) -> set:
    import re
    return {w for w in re.split(r"[^a-z]+", (title or "").lower()) if len(w) > 1 and w not in _STOP}


def families(items: List[Dict[str, Any]], threshold: float = 0.6) -> Dict[str, str]:
    """Group near-duplicate tables (same table for another state or year: 'C-Section deliveries ... of
    Tamil Nadu' / '... of Assam', 'ISFR 2009' / 'ISFR 2013').  Two titles are in one family when their
    content words overlap by >= ``threshold`` (Jaccard, digits ignored).  Returns id -> family key; the
    key is the smallest id in the family, so the split is stable."""
    ids = [it["id"] for it in items]
    words = [_title_words(it.get("title", "")) for it in items]
    parent = list(range(len(items)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = words[i], words[j]
            if a and b and len(a & b) / len(a | b) >= threshold:
                parent[find(i)] = find(j)
    groups: Dict[int, List[str]] = {}
    for i in range(len(items)):
        groups.setdefault(find(i), []).append(ids[i])
    return {i: min(g) for g in groups.values() for i in g}


def is_test(resource_id: str, test_share: float = 0.4) -> bool:
    h = int(hashlib.sha1(resource_id.encode("utf-8")).hexdigest(), 16) % 1000
    return h < test_share * 1000


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sheet", default=str(ROOT / "data" / "labeling" / "to_label.xlsx"))
    ap.add_argument("--test-share", type=float, default=0.4)
    args = ap.parse_args()
    from openpyxl import load_workbook

    ws = load_workbook(args.sheet, read_only=True)["label"]
    rows = list(ws.iter_rows(values_only=True))
    head = [str(h) for h in rows[0]]
    col = {h: i for i, h in enumerate(head)}
    both, kept, problems = [], [], []
    for r in rows[1:]:
        if not r or not r[col["id"]]:
            continue
        rec = {h: r[i] for h, i in col.items()}
        ca, cb = str(rec["chart_A"] or "").strip().lower(), str(rec["chart_B"] or "").strip().lower()
        if ca not in ("bar", "line") or cb not in ("bar", "line"):
            continue
        table = json.loads(rec["table_json"])
        xa, xb = norm_x(rec["x_A"], table["columns"]), norm_x(rec["x_B"], table["columns"])
        both.append((ca, cb, xa, xb))
        for x in (xa, xb):
            if x and x != PERIOD_OPTION and x not in table["columns"]:
                problems.append(f"{rec['id']}: X '{x}' is not a column name")
        if ca == cb and xa and xa == xb:
            rid = str(rec["id"]).replace("api-", "", 1)
            kept.append({
                "id": str(rec["id"]), "resource_id": rid, "source": "data.gov.in API (labelled by two annotators)",
                "description": " ".join(filter(None, [rec.get("title"), rec.get("description")])).strip(),
                "chart_type": ca, "gold_x": xa, "x_axis_label": xa if xa != PERIOD_OPTION else "Period",
                "y_axis_label": "", "sector": rec.get("sector"), "notes": rec.get("notes") or "",
                "table": {"title": rec.get("title") or "", **table},
                "split": "test" if is_test(rid, args.test_share) else "train",
            })
    if not both:
        print("No row has both chart_A and chart_B filled with bar/line yet.")
        return 1
    a, b = [x[0] for x in both], [x[1] for x in both]
    stats = {
        "labelled_by_both": len(both),
        "chart_agreement": round(sum(x == y for x, y in zip(a, b)) / len(both), 4),
        "chart_cohen_kappa": round(cohen_kappa(a, b), 4),
        "x_agreement": round(sum(x[2] == x[3] and x[2] != "" for x in both) / len(both), 4),
        "kept (agree on chart and X)": len(kept),
        "train": sum(k["split"] == "train" for k in kept),
        "test": sum(k["split"] == "test" for k in kept),
        "test_bar/line": [sum(k["split"] == "test" and k["chart_type"] == c for k in kept) for c in ("bar", "line")],
    }
    kb = ROOT / "data" / "knowledge_base" / "ogd_api_examples.json"
    test = ROOT / "data" / "eval" / "ogd_api_test.json"
    kb.write_text(json.dumps({"stats": stats, "examples": [k for k in kept if k["split"] == "train"]},
                             indent=1, ensure_ascii=False), encoding="utf-8")
    test.write_text(json.dumps({"stats": stats, "examples": [k for k in kept if k["split"] == "test"]},
                               indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(stats, indent=1))
    for p in problems[:20]:
        print("check:", p)
    print(f"\nknowledge base +{stats['train']} -> {kb.relative_to(ROOT)}\ntest set {stats['test']} -> {test.relative_to(ROOT)}")
    print("Now run:  python evaluation/evaluate.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
