"""Show held-out OGD API test tables one by one: the table, the label, and what the system predicted.

    python evaluation/inspect_cases.py              # 10 random test tables
    python evaluation/inspect_cases.py -n 25        # 25 random tables
    python evaluation/inspect_cases.py --errors     # only the tables the system gets wrong
    python evaluation/inspect_cases.py --line       # only tables labelled as line charts
    python evaluation/inspect_cases.py --seed 7     # a different random sample

Use it to check the labels and the predictions by eye.  If you disagree with a label, change it in
data/labeling/annotations.json, run scripts/ogd_apply_annotations.py and evaluation/evaluate.py again.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.knowledge_base import build_profile, load_examples  # noqa: E402
from pipeline.profile import map_axes  # noqa: E402
from pipeline.recommender import Recommender  # noqa: E402
from pipeline.table import Table  # noqa: E402

PERIOD = "__period_columns__"


def short(v, n=18):
    s = str(v)
    return s if len(s) <= n else s[: n - 1] + "…"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", type=int, default=10, help="how many tables to show")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--errors", action="store_true", help="only show tables the system gets wrong")
    ap.add_argument("--line", action="store_true", help="only tables labelled line")
    ap.add_argument("--bar", action="store_true", help="only tables labelled bar")
    args = ap.parse_args()

    path = ROOT / "data" / "eval" / "ogd_api_test.json"
    if not path.exists():
        print("No test set yet: run scripts/ogd_apply_annotations.py first.")
        return 1
    tests = json.loads(path.read_text(encoding="utf-8"))["examples"]
    rec = Recommender(list(load_examples()))
    rows = []
    for e in tests:
        if (args.line and e["chart_type"] != "line") or (args.bar and e["chart_type"] != "bar"):
            continue
        t = Table(e["table"]["columns"], e["table"]["rows"], e["table"].get("title", ""))
        try:
            m = map_axes(t, e["description"])
        except ValueError as exc:
            rows.append((e, None, None, f"could not map axes: {exc}"))
            continue
        r = rec.recommend(m, build_profile(m, e["description"]), e["description"])
        px = PERIOD if m.orientation == "pivoted" else m.x_field
        rows.append((e, r, px, ""))
    if args.errors:
        rows = [x for x in rows if x[1] is None or x[1].chart_type != x[0]["chart_type"] or x[2] != x[0]["gold_x"]]
    random.Random(args.seed).shuffle(rows)
    rows = rows if args.errors else rows[: args.n]

    for i, (e, r, px, err) in enumerate(rows, 1):
        t = e["table"]
        print("=" * 100)
        print(f"[{i}] {t.get('title', '')[:95]}")
        print(f"    sector: {e.get('sector')}   source: {e.get('resource_id')}")
        print("    columns: " + " | ".join(short(c, 24) for c in t["columns"]))
        for row in t["rows"][:5]:
            print("      " + " | ".join(short(v) for v in row))
        if len(t["rows"]) > 5:
            print(f"      ... ({len(t['rows'])} rows)")
        gx = "the years in the column headers" if e["gold_x"] == PERIOD else e["gold_x"]
        print(f"    LABEL     : {e['chart_type']:4s}  X = {gx}")
        if err:
            print(f"    PREDICTED : error - {err}")
            continue
        pxs = "the years in the column headers" if px == PERIOD else px
        ok = "OK " if (r.chart_type == e["chart_type"] and px == e["gold_x"]) else "MISS"
        print(f"    PREDICTED : {r.chart_type:4s}  X = {pxs}   -> {ok}")
        print(f"    why       : {r.reasons[0] if r.reasons else ''}")
    print("=" * 100)
    n_ok = sum(1 for e, r, px, _ in rows if r and r.chart_type == e["chart_type"] and px == e["gold_x"])
    print(f"{n_ok}/{len(rows)} shown tables correct (chart type and X axis). "
          f"Full numbers: python evaluation/evaluate.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
