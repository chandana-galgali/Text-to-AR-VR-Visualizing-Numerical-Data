"""Evaluate the Text -> AR/VR pipeline and write a report.

    python evaluation/evaluate.py                 # offline: rules + TF-IDF retrieval
    python evaluation/evaluate.py --llm           # LLM extraction through Ollama
    python evaluation/evaluate.py --llm --rag-mode llm --embeddings ollama   # fully LLM-based

Three benchmarks
----------------
A. **OGD chart selection & axis mapping** (48 real data.gov.in tables, labels
   chosen by the project team).  Leave-one-out: each table is scored with
   itself removed from the knowledge base, so retrieval cannot just look up
   its own answer.  Inputs are the table plus its description.  A case
   *passes* only when the chart type matches the label AND the X axis
   matches the hand annotation AND the Y fields are numeric measures.
   Ablations show what each part of the recommender contributes, and a
   re-implementation of the original 1-nearest-neighbour approach is
   included as a baseline.
B. **Text prompts -> chart** (25 dev prompts incl. the 5 original live-demo
   prompts, and 20 held-out prompts never used for tuning): extraction
   exact match and cell-level F1, chart type, X kind.
C. **OGD-derived text** - single-series OGD tables written out as prose with
   three templates, so text->table->chart is tested against real values and
   real chart labels.

Results go to ``evaluation/results/`` (JSON + Markdown).
"""
from __future__ import annotations

import argparse
import json
import math
import re
import statistics
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pipeline.extract import HybridExtractor, RuleExtractor  # noqa: E402
from pipeline.knowledge_base import Example, build_profile, load_examples  # noqa: E402
from pipeline.numbers import parse_number  # noqa: E402
from pipeline.ollama_client import OllamaClient  # noqa: E402
from pipeline.profile import map_axes  # noqa: E402
from pipeline.recommender import CHARTS, Recommender  # noqa: E402
from pipeline.retrieval import Retriever, TfidfIndex  # noqa: E402

PERIOD_GOLD = "__period_columns__"
RESULTS = ROOT / "evaluation" / "results"


# ----------------------------------------------------------------------------- stats
def wilson(k: int, n: int, z: float = 1.96) -> Tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def rate(k: int, n: int) -> Dict[str, Any]:
    lo, hi = wilson(k, n)
    return {"correct": k, "total": n, "accuracy": round(k / n, 4) if n else None,
            "ci95": [round(lo, 4), round(hi, 4)]}


def per_class(gold: Sequence[str], pred: Sequence[str]) -> Dict[str, Any]:
    labels = sorted(set(gold) | set(pred))
    out, f1s = {}, []
    for c in labels:
        tp = sum(g == c and p == c for g, p in zip(gold, pred))
        fp = sum(g != c and p == c for g, p in zip(gold, pred))
        fn = sum(g == c and p != c for g, p in zip(gold, pred))
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        out[c] = {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "support": tp + fn}
        if tp + fn:
            f1s.append(f1)
    out["macro_f1"] = round(sum(f1s) / len(f1s), 4) if f1s else 0.0
    out["confusion"] = {g: dict(Counter(p for gg, p in zip(gold, pred) if gg == g)) for g in sorted(set(gold))}
    return out


# ----------------------------------------------------------------------------- A. OGD
def _pred_x(mapping) -> str:
    return PERIOD_GOLD if mapping.orientation == "pivoted" else mapping.x_field


def _y_valid(mapping) -> bool:
    if not mapping.series:
        return False
    vals = [v for s in mapping.series for v in s.values if v is not None]
    if not vals:
        return False
    if mapping.orientation == "pivoted":
        return True
    bad = {mapping.x_field.lower()}
    return all(f.lower() not in bad and not re.match(r"^\s*(s\.?|sl\.?|sr\.?)\s*no", f, re.I) for f in mapping.y_fields)


def original_baseline(examples: Sequence[Example]) -> List[str]:
    """Re-implementation of the original system's decision rule:
    embed the JSON table, return the chart type of the single nearest
    stored row (whose text was the full spreadsheet row minus the label).
    TF-IDF stands in for nomic-embed-text so it can run offline."""
    preds = []
    for i, e in enumerate(examples):
        others = [x for j, x in enumerate(examples) if j != i]
        docs = [f"{x.description} {json.dumps(x.table.records()[:40], default=str)} {x.x_axis_label} "
                f"{x.y_axis_label}" for x in others]
        idx = TfidfIndex(docs)
        sims = idx.similarities(json.dumps(e.table.records()[:40], default=str))
        preds.append(others[max(range(len(others)), key=lambda k: sims[k])].chart_type)
    return preds


def bench_ogd(rag_mode: str, embeddings: str, client: Optional[OllamaClient]) -> Dict[str, Any]:
    all_examples = list(load_examples())
    ogd = [e for e in all_examples if e.id.startswith("ogd-")]  # the original 48 (API examples only help retrieval)
    retriever = Retriever(all_examples, encoder=embeddings, client=client)
    rec = Recommender(all_examples, retriever)
    variants = {
        "hybrid (table + description)": {"text": True},
        "hybrid (table only, no text)": {"text": False},
    }
    out: Dict[str, Any] = {"n": len(ogd), "variants": {}, "cases": []}
    for vname, cfg in variants.items():
        gold, pred, xs_ok, ys_ok, passes = [], [], 0, 0, 0
        abl = defaultdict(list)
        for e in ogd:
            text = e.description if cfg["text"] else ""
            mapping = map_axes(e.table, text)
            prof = build_profile(mapping, text)
            r = rec.recommend(mapping, prof, text, exclude_ids=[e.id], mode=rag_mode, client=client)
            x_ok = _pred_x(mapping) == e.gold_x
            y_ok = _y_valid(mapping)
            ok = r.chart_type == e.chart_type and x_ok and y_ok
            gold.append(e.chart_type)
            pred.append(r.chart_type)
            xs_ok += x_ok
            ys_ok += y_ok
            passes += ok
            comp = r.components
            for name, scores in (("structure only", comp["structure"]), ("retrieval only (k=5)", comp["retrieval"]),
                                 ("text cues only", comp["text"])):
                abl[name].append(max(CHARTS, key=lambda c: (scores[c], c == "bar")))
            if cfg["text"]:
                out["cases"].append({
                    "id": e.id, "row": e.extra.get("row"), "gold_chart": e.chart_type, "pred_chart": r.chart_type,
                    "gold_x": e.gold_x, "pred_x": _pred_x(mapping), "x_ok": x_ok, "y_ok": y_ok, "pass": ok,
                    "scores": {k: round(v, 3) for k, v in r.scores.items()},
                    "neighbors": [n.example.id + ":" + n.example.chart_type for n in r.neighbors],
                    "note": e.extra.get("annotation_note", ""), "summary": e.summary(90)})
        v = {"chart_type": rate(sum(g == p for g, p in zip(gold, pred)), len(gold)),
             "per_class": per_class(gold, pred), "x_axis": rate(xs_ok, len(gold)),
             "y_fields_valid": rate(ys_ok, len(gold)), "pass (type + x + y)": rate(passes, len(gold)),
             "ablations": {k: rate(sum(g == p for g, p in zip(gold, ps)), len(gold)) for k, ps in abl.items()}}
        out["variants"][vname] = v
    gold = [e.chart_type for e in ogd]
    maj = Counter(gold).most_common(1)[0][0]
    out["baselines"] = {
        f"majority class ({maj})": rate(sum(g == maj for g in gold), len(gold)),
        "original method (1-NN over embedded JSON, TF-IDF proxy)": rate(
            sum(g == p for g, p in zip(gold, original_baseline(ogd))), len(gold)),
    }
    return out


# ----------------------------------------------------------------------------- B. prompts
def _norm_label(s: Any) -> str:
    return re.sub(r"[^a-z0-9+#]+", " ", str(s).lower()).strip()


def table_pairs(spec_or_table) -> List[Tuple[str, float]]:
    xs = spec_or_table["x"]["values"]
    ys = spec_or_table["series"][0]["values"] if spec_or_table["series"] else []
    return [(_norm_label(x), y) for x, y in zip(xs, ys)]


def cell_f1(pred: List[Tuple[str, float]], gold: List[Tuple[str, float]]) -> Tuple[float, float, float]:
    def match(a, b):
        return a[0] == b[0] and a[1] is not None and abs(a[1] - b[1]) <= 1e-6 * max(1, abs(b[1]))
    tp = sum(any(match(p, g) for g in gold) for p in pred)
    prec = tp / len(pred) if pred else 0.0
    rec = sum(any(match(p, g) for p in pred) for g in gold) / len(gold) if gold else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return prec, rec, f1


def bench_prompts(path: Path, pipeline, label: str) -> Dict[str, Any]:
    prompts = json.loads(path.read_text(encoding="utf-8"))["prompts"]
    rows, f1s, times = [], [], []
    exact = chart_ok = kind_ok = passes = errors = 0
    methods = Counter()
    for p in prompts:
        g = p["gold"]
        gold_pairs = [(_norm_label(x), float(y)) for x, y in zip(g["x"], g["y"])]
        t0 = time.perf_counter()
        try:
            spec = pipeline.run(p["text"])
        except Exception as exc:  # noqa: BLE001 - we report every failure
            errors += 1
            rows.append({"id": p["id"], "error": str(exc)[:200]})
            f1s.append(0.0)
            continue
        times.append((time.perf_counter() - t0) * 1000)
        pairs = table_pairs(spec)
        _, _, f1 = cell_f1(pairs, gold_pairs)
        is_exact = pairs == gold_pairs
        c_ok = spec["chart_type"] == g["chart_type"]
        k_ok = spec["x"]["kind"] == g["x_kind"]
        exact += is_exact
        chart_ok += c_ok
        kind_ok += k_ok
        passes += is_exact and c_ok and k_ok
        f1s.append(f1)
        methods[spec["extraction"].get("method", "?")] += 1
        rows.append({"id": p["id"], "chart": spec["chart_type"], "gold_chart": g["chart_type"],
                     "x_kind": spec["x"]["kind"], "exact_table": is_exact, "cell_f1": round(f1, 3),
                     "method": spec["extraction"].get("method"), "grounding": spec["extraction"].get("grounding")})
    n = len(prompts)
    return {"name": label, "n": n, "extraction_exact": rate(exact, n), "cell_f1_mean": round(statistics.mean(f1s), 4),
            "chart_type": rate(chart_ok, n), "x_kind": rate(kind_ok, n),
            "pass (exact table + chart + x kind)": rate(passes, n), "errors": errors,
            "extraction_methods": dict(methods),
            "latency_ms_median": round(statistics.median(times), 1) if times else None, "cases": rows}


# ----------------------------------------------------------------------------- C. OGD-derived text
TEMPLATES = [
    lambda lead, pairs: f"{lead} " + ", ".join(f"{x}: {v}" for x, v in pairs) + ".",
    lambda lead, pairs: f"{lead} " + ", ".join(f"in {x} it was {v}" for x, v in pairs) + ".",
    lambda lead, pairs: f"{lead} The figures were " + ", ".join(f"{v} in {x}" if re.match(r"(19|20)\d{2}", str(x))
                                                                 else f"{x} {v}" for x, v in pairs) + ".",
]


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def bench_ogd_text(pipeline) -> Dict[str, Any]:
    ogd = [e for e in load_examples() if e.id.startswith("ogd-")]
    rows, f1s = [], []
    exact = chart_ok = n = 0
    for e in ogd:
        m = e.mapping
        if m is None or m.orientation != "long" or m.n_series != 1 or not (3 <= m.n_points <= 40):
            continue
        vals = m.series[0].values
        if any(v is None for v in vals):
            continue
        lead = re.split(r"(?<=\.)\s", e.description.strip(), maxsplit=1)[0]
        pairs = [(x, _fmt(v)) for x, v in zip(m.x_values, vals)]
        text = TEMPLATES[n % len(TEMPLATES)](lead, pairs)
        n += 1
        gold_pairs = [(_norm_label(x), float(v)) for x, v in zip(m.x_values, vals)]
        try:
            spec = pipeline.run(text)
        except Exception as exc:  # noqa: BLE001
            rows.append({"id": e.id, "error": str(exc)[:160]})
            f1s.append(0.0)
            continue
        got = table_pairs(spec)
        # the description's lead sentence may itself contain numbers; score only the plotted pairs
        _, _, f1 = cell_f1(got, gold_pairs)
        is_exact = got == gold_pairs
        exact += is_exact
        chart_ok += spec["chart_type"] == e.chart_type
        f1s.append(f1)
        rows.append({"id": e.id, "template": (n - 1) % len(TEMPLATES), "chart": spec["chart_type"],
                     "gold_chart": e.chart_type, "exact_table": is_exact, "cell_f1": round(f1, 3),
                     "method": spec["extraction"].get("method")})
    return {"n": n, "extraction_exact": rate(exact, n), "cell_f1_mean": round(statistics.mean(f1s), 4) if f1s else None,
            "chart_type_vs_ogd_label": rate(chart_ok, n), "cases": rows}


# ----------------------------------------------------------------------------- D. OGD API test set
def bench_api_test(rag_mode: str, embeddings: str, client) -> Optional[Dict[str, Any]]:
    """Held-out tables collected from the OGD API and labelled by two people
    (scripts/ogd_collect.py + scripts/ogd_import_labels.py).  None of them is in
    the knowledge base, so this is a true test set."""
    path = ROOT / "data" / "eval" / "ogd_api_test.json"
    if not path.exists():
        return None
    from pipeline.table import Table
    data = json.loads(path.read_text(encoding="utf-8"))
    examples = list(load_examples())
    rec = Recommender(examples, Retriever(examples, encoder=embeddings, client=client))
    gold, pred, xs_ok, passes, cases = [], [], 0, 0, []
    by_sector: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
    for e in data["examples"]:
        t = Table(e["table"]["columns"], e["table"]["rows"], e["table"].get("title", ""))
        try:
            m = map_axes(t, e["description"])
        except ValueError as exc:
            gold.append(e["chart_type"]); pred.append("error"); cases.append({"id": e["id"], "error": str(exc)})
            by_sector[e.get("sector") or "?"][1] += 1
            continue
        prof = build_profile(m, e["description"])
        r = rec.recommend(m, prof, e["description"], mode=rag_mode, client=client)
        x_ok = _pred_x(m) == e["gold_x"]
        ok = r.chart_type == e["chart_type"] and x_ok and _y_valid(m)
        gold.append(e["chart_type"]); pred.append(r.chart_type)
        xs_ok += x_ok; passes += ok
        by_sector[e.get("sector") or "?"][0] += ok
        by_sector[e.get("sector") or "?"][1] += 1
        cases.append({"id": e["id"], "sector": e.get("sector"), "gold_chart": e["chart_type"], "pred_chart": r.chart_type,
                      "gold_x": e["gold_x"], "pred_x": _pred_x(m), "pass": ok, "title": e["table"].get("title", "")[:90]})
    n = len(gold)
    return {"n": n, "label_stats": data.get("stats", {}), "chart_type": rate(sum(g == p for g, p in zip(gold, pred)), n),
            "per_class": per_class(gold, pred), "x_axis": rate(xs_ok, n), "pass (type + x + y)": rate(passes, n),
            "pass_by_sector": {k: f"{v[0]}/{v[1]}" for k, v in sorted(by_sector.items())},
            "majority_baseline": rate(max(gold.count("bar"), gold.count("line")), n), "cases": cases}


# ----------------------------------------------------------------------------- report
def pct(r: Dict[str, Any]) -> str:
    if r["accuracy"] is None:
        return "n/a"
    return f"{r['accuracy'] * 100:.1f}% ({r['correct']}/{r['total']}, 95% CI {r['ci95'][0] * 100:.0f}–{r['ci95'][1] * 100:.0f}%)"


def write_report(res: Dict[str, Any], path: Path) -> None:
    L = [f"# Evaluation report — `{res['config']['name']}`", "",
         f"Generated {res['generated']} · extraction: **{res['config']['extraction']}** · "
         f"RAG mode: **{res['config']['rag_mode']}** · retrieval encoder: **{res['config']['embeddings']}**", ""]
    A = res["ogd"]
    L += ["## A. OGD chart selection and axis mapping (leave-one-out, 48 tables)", "",
          "| Input | Chart type | X axis | Y fields valid | Pass (type + X + Y) | Macro-F1 |", "|---|---|---|---|---|---|"]
    for name, v in A["variants"].items():
        L.append(f"| {name} | {pct(v['chart_type'])} | {pct(v['x_axis'])} | {pct(v['y_fields_valid'])} | "
                 f"{pct(v['pass (type + x + y)'])} | {v['per_class']['macro_f1']:.3f} |")
    main = next(iter(A["variants"].values()))
    L += ["", "**Ablations and baselines (chart type only, table + description):**", "", "| Method | Chart type |",
          "|---|---|"]
    for k, r in main["ablations"].items():
        L.append(f"| {k} | {pct(r)} |")
    for k, r in A["baselines"].items():
        L.append(f"| {k} | {pct(r)} |")
    L += ["", "**Confusion (gold → predicted):** " + "; ".join(
        f"{g}: " + ", ".join(f"{p}×{c}" for p, c in d.items()) for g, d in main["per_class"]["confusion"].items()), ""]
    fails = [c for c in A["cases"] if not c["pass"]]
    if fails:
        L += ["**Failed cases** (all listed — nothing hidden):", "", "| Row | Gold | Pred | Gold X | Pred X | Note |",
              "|---|---|---|---|---|---|"]
        for c in fails:
            L.append(f"| {c['row']} | {c['gold_chart']} | {c['pred_chart']} | {c['gold_x']} | {c['pred_x']} | "
                     f"{(c['note'] or c['summary']).replace('|', '/')[:120]} |")
    for key in ("prompts_dev", "prompts_heldout", "prompts_heldout2"):
        B = res[key]
        L += ["", f"## B. {B['name']} ({B['n']} prompts)", "",
              f"- Table extracted exactly: {pct(B['extraction_exact'])}; mean cell F1 {B['cell_f1_mean']:.3f}",
              f"- Chart type: {pct(B['chart_type'])}",
              f"- X axis kind (time vs category): {pct(B['x_kind'])}",
              f"- End-to-end pass (exact table + chart + X kind): {pct(B['pass (exact table + chart + x kind)'])}",
              f"- Extraction method used: {B['extraction_methods']}; errors: {B['errors']}; "
              f"median latency {B['latency_ms_median']} ms"]
        bad = [c for c in B["cases"] if c.get("error") or not (c.get("exact_table") and c["chart"] == c["gold_chart"])]
        if bad:
            L.append("- Misses: " + "; ".join(
                f"{c['id']} ({c.get('error') or ('table' if not c['exact_table'] else '') + (' chart ' + c['chart'] + '≠' + c['gold_chart'] if c['chart'] != c['gold_chart'] else '')})"
                for c in bad))
    D = res.get("ogd_api_test")
    if D:
        st = D["label_stats"]
        L += ["", f"## D. Held-out OGD API tables ({D['n']} tables, labelled by two annotators, never in the knowledge base)", "",
              f"- Annotator agreement on chart type: {st.get('chart_agreement')} (Cohen's kappa {st.get('chart_cohen_kappa')}); "
              f"on X axis: {st.get('x_agreement')}",
              f"- Chart type: {pct(D['chart_type'])} (majority-class baseline {pct(D['majority_baseline'])}); "
              f"macro-F1 {D['per_class']['macro_f1']:.3f}",
              f"- X axis: {pct(D['x_axis'])}",
              f"- Pass (type + X + Y): {pct(D['pass (type + x + y)'])}",
              "- Pass by sector: " + ", ".join(f"{k} {v}" for k, v in D["pass_by_sector"].items())]
    C = res["ogd_text"]
    L += ["", f"## C. OGD tables written out as prose ({C['n']} single-series tables, 3 templates)", "",
          f"- Table extracted exactly: {pct(C['extraction_exact'])}; mean cell F1 {C['cell_f1_mean']}",
          f"- Chart type vs the team's OGD label: {pct(C['chart_type_vs_ogd_label'])}", "",
          "## How to read this", "",
          "- The OGD labels were chosen by the project team; a few are debatable (e.g. year-wise data drawn as bars). "
          "Disagreements are counted as errors, never relabelled.",
          "- The axis rules and recommender weights were designed while looking at the OGD sheet, so benchmark A is "
          "a development-set score. Held-out set 2 is the fairest estimate for new inputs.",
          "- History of the offline extractor: held-out set 1 scored 70% (14/20) on first contact; the failure "
          "patterns it revealed ('340 on Monday', '420 support candidate A', 'Q1 FY24', '°C', '1,200 units for the "
          "Basic model') were then fixed, which is why set 1 is now counted as development data.",
          "- Wilson 95% confidence intervals are wide because the datasets are small; treat differences of a few "
          "points as noise.", ""]
    path.write_text("\n".join(L), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--llm", action="store_true", help="use Ollama for text->table extraction")
    ap.add_argument("--rag-mode", default="hybrid", choices=["hybrid", "llm"])
    ap.add_argument("--embeddings", default="tfidf", choices=["tfidf", "ollama", "auto"])
    ap.add_argument("--name", default=None, help="name for the result files")
    args = ap.parse_args()

    from pipeline.core import TextToChartPipeline

    client = OllamaClient() if (args.llm or args.rag_mode == "llm" or args.embeddings != "tfidf") else None
    if client and not client.available():
        print(f"Ollama is not reachable at {client.host}. Start it with `ollama serve` and pull the models:\n"
              f"  ollama pull {client.model}\n  ollama pull {client.embed_model}")
        return 2
    name = args.name or ("offline" if not client else
                         f"{'llm' if args.llm else 'rules'}-{args.rag_mode}-{args.embeddings}")
    pipe = TextToChartPipeline(use_llm=args.llm, rag_mode=args.rag_mode, embeddings=args.embeddings, client=client)
    if not args.llm:
        pipe.extractor = HybridExtractor(use_llm=False)
    t0 = time.time()
    res = {
        "config": {"name": name, "extraction": "llm (" + client.model + ")" if args.llm else "rules (offline)",
                   "rag_mode": args.rag_mode, "embeddings": args.embeddings},
        "generated": time.strftime("%Y-%m-%d %H:%M"),
        "ogd": bench_ogd(args.rag_mode, args.embeddings, client),
        "prompts_dev": bench_prompts(ROOT / "data/eval/text_prompts.json", pipe, "Text prompts — dev set (incl. 5 live-demo prompts)"),
        "prompts_heldout": bench_prompts(ROOT / "data/eval/heldout_prompts.json", pipe,
                                         "Text prompts — held-out set 1 (used once to find gaps, then fixed: now dev)"),
        "prompts_heldout2": bench_prompts(ROOT / "data/eval/heldout2_prompts.json", pipe,
                                          "Text prompts — held-out set 2 (fresh, never tuned on)"),
        "ogd_text": bench_ogd_text(pipe),
        "ogd_api_test": bench_api_test(args.rag_mode, args.embeddings, client),
    }
    res["runtime_s"] = round(time.time() - t0, 1)
    RESULTS.mkdir(parents=True, exist_ok=True)
    (RESULTS / f"metrics_{name}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    write_report(res, RESULTS / f"report_{name}.md")
    main_v = next(iter(res["ogd"]["variants"].values()))
    print(f"[{name}] OGD chart type {pct(main_v['chart_type'])}")
    print(f"[{name}] OGD X axis     {pct(main_v['x_axis'])}")
    print(f"[{name}] OGD pass       {pct(main_v['pass (type + x + y)'])}")
    for key in ("prompts_dev", "prompts_heldout", "prompts_heldout2"):
        b = res[key]
        print(f"[{name}] {b['name']}: chart {pct(b['chart_type'])}; exact table {pct(b['extraction_exact'])}")
    print(f"[{name}] OGD-derived text: exact {pct(res['ogd_text']['extraction_exact'])}; "
          f"chart {pct(res['ogd_text']['chart_type_vs_ogd_label'])}")
    if res["ogd_api_test"]:
        d = res["ogd_api_test"]
        print(f"[{name}] OGD API held-out ({d['n']}): chart {pct(d['chart_type'])}; X {pct(d['x_axis'])}; "
              f"pass {pct(d['pass (type + x + y)'])}")
    else:
        print(f"[{name}] OGD API held-out: not available yet (run scripts/ogd_collect.py, label, ogd_import_labels.py)")
    print(f"report: {RESULTS / f'report_{name}.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
