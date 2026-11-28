"""Build the knowledge base / test split from single-annotator annotations.

    python scripts/ogd_apply_annotations.py

Reads data/labeling/candidates.json (from ogd_collect.py) and
data/labeling/annotations.json:

    {"annotator": "who labelled", "guideline": "...",
     "labels": {"api-<id>": {"chart": "bar|line|skip", "x": "<column name>|__period_columns__", "note": ""}}}

and writes the same two files as ogd_import_labels.py (60% knowledge base,
40% held-out test, split by family of near-duplicate tables so it never changes
and twins never straddle the split).  Use this when
there is only one annotator; with two independent annotators prefer
ogd_import_labels.py, which also reports agreement.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from ogd_import_labels import PERIOD_OPTION, families, is_test, norm_x  # noqa: E402


def main(test_share: float = 0.4) -> int:
    lab_dir = ROOT / "data" / "labeling"
    cands = {c["id"]: c for c in json.loads((lab_dir / "candidates.json").read_text(encoding="utf-8"))}
    ann = json.loads((lab_dir / "annotations.json").read_text(encoding="utf-8"))
    fam = families(list(cands.values()))
    kept, skipped, bad = [], 0, []
    for cid, lab in ann["labels"].items():
        c = cands.get(cid)
        if c is None:
            bad.append(f"{cid}: not in candidates.json")
            continue
        chart = str(lab.get("chart", "")).lower()
        if chart not in ("bar", "line"):
            skipped += 1
            continue
        x = norm_x(lab.get("x"), c["table"]["columns"])
        if not x or (x != PERIOD_OPTION and x not in c["table"]["columns"]):
            bad.append(f"{cid}: X '{lab.get('x')}' is not a column")
            continue
        rid = c["resource_id"]
        kept.append({
            "id": cid, "resource_id": rid, "source": f"data.gov.in API (annotated by {ann.get('annotator', '?')})",
            "description": " ".join(filter(None, [c.get("title"), c.get("description")
                                                   if c.get("description") != c.get("title") else ""])).strip(),
            "chart_type": chart, "gold_x": x, "x_axis_label": x if x != PERIOD_OPTION else "Period",
            "y_axis_label": "", "sector": c.get("sector"), "notes": lab.get("note", ""),
            "table": {"title": c.get("title", ""), **c["table"]},
            "family": fam[cid], "split": "test" if is_test(fam[cid], test_share) else "train",
        })
    stats = {
        "annotator": ann.get("annotator"), "single_annotator": True, "annotated": len(ann["labels"]),
        "skipped (not chartable as bar/line)": skipped, "kept": len(kept),
        "train": sum(k["split"] == "train" for k in kept), "test": sum(k["split"] == "test" for k in kept),
        "test_bar/line": [sum(k["split"] == "test" and k["chart_type"] == c for k in kept) for c in ("bar", "line")],
        "train_bar/line": [sum(k["split"] == "train" and k["chart_type"] == c for k in kept) for c in ("bar", "line")],
        "families": len({k["family"] for k in kept}),
        "sectors": len({k["sector"] for k in kept}),
    }
    (ROOT / "data/knowledge_base/ogd_api_examples.json").write_text(json.dumps(
        {"stats": stats, "guideline": ann.get("guideline", ""), "examples": [k for k in kept if k["split"] == "train"]},
        indent=1, ensure_ascii=False), encoding="utf-8")
    (ROOT / "data/eval/ogd_api_test.json").write_text(json.dumps(
        {"stats": stats, "guideline": ann.get("guideline", ""), "examples": [k for k in kept if k["split"] == "test"]},
        indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(stats, indent=1))
    for b in bad[:30]:
        print("check:", b)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
