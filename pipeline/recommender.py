"""Stage 2 (RAG): choose the chart type (bar or line) using retrieved OGD examples.

``Recommender.recommend`` combines three normalised score vectors over
``{bar, line}``:

* **retrieval**  (weight 0.35) - similarity-weighted vote of the k nearest
  knowledge-base examples;
* **structure**  (weight 0.45) - visualisation conventions applied to the
  table profile (time on X -> line; categories on X -> bar);
* **text cues**  (weight 0.20) - trend words favour line, comparison words
  favour bar.

An explicit request in the text ("as a bar chart") overrides the scores.  The
weights were fixed before running the evaluation and are reported, with
ablations, in ``evaluation/results``.

``mode="llm"`` instead gives the retrieved examples and the profile to the
local LLM as few-shot context and asks it for ``{chart_type, reason}``; its
answer is validated and the scoring result is used whenever the LLM is
unavailable or answers with something else.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence

from .knowledge_base import Example, Profile, load_examples
from .ollama_client import OllamaClient, OllamaUnavailable
from .profile import AxisMapping
from .retrieval import Neighbor, Retriever

CHARTS = ("bar", "line")
WEIGHTS = {"structure": 0.45, "retrieval": 0.35, "text": 0.20}


@dataclass
class Recommendation:
    chart_type: str
    confidence: float
    scores: Dict[str, float]
    components: Dict[str, Dict[str, float]]
    reasons: List[str]
    neighbors: List[Neighbor] = field(default_factory=list)
    method: str = "hybrid"
    alternatives: List[str] = field(default_factory=list)

    def to_dict(self):
        return {"chart_type": self.chart_type, "confidence": round(self.confidence, 3),
                "scores": {k: round(v, 3) for k, v in self.scores.items()},
                "components": {k: {c: round(x, 3) for c, x in v.items()} for k, v in self.components.items()},
                "reasons": self.reasons, "method": self.method, "alternatives": self.alternatives,
                "neighbors": [n.to_dict() for n in self.neighbors]}


def _normalise(d: Dict[str, float]) -> Dict[str, float]:
    s = sum(max(d.get(c, 0.0), 0.0) for c in CHARTS)
    return {c: (max(d.get(c, 0.0), 0.0) / s if s else 1.0 / len(CHARTS)) for c in CHARTS}


def structure_scores(p: Profile) -> Dict[str, float]:
    if p.x_kind == "temporal":
        s = {"line": 0.75, "bar": 0.25} if p.n_points > 3 else {"line": 0.4, "bar": 0.6}
    elif p.x_kind == "categorical":
        s = {"bar": 0.9, "line": 0.1}
    else:
        s = {"bar": 0.6, "line": 0.4}
    return _normalise(s)


def text_scores(p: Profile) -> Dict[str, float]:
    s = {"line": float(p.trend_cues), "bar": float(p.compare_cues)}
    if not any(s.values()):
        return {c: 1.0 / len(CHARTS) for c in CHARTS}
    return _normalise(s)


def retrieval_scores(neighbors: Sequence[Neighbor]) -> Dict[str, float]:
    s = {c: 0.0 for c in CHARTS}
    for n in neighbors:
        if n.example.chart_type in s:
            s[n.example.chart_type] += max(n.similarity, 0.0)
    return _normalise(s)


class Recommender:
    def __init__(self, examples: Optional[Sequence[Example]] = None, retriever: Optional[Retriever] = None,
                 k: int = 5, weights: Optional[Dict[str, float]] = None):
        self.examples = list(examples) if examples is not None else list(load_examples())
        self.retriever = retriever or Retriever(self.examples)
        self.k = k
        self.weights = dict(weights or WEIGHTS)

    def recommend(self, mapping: AxisMapping, profile: Profile, text: str = "",
                  exclude_ids: Sequence[str] = (), mode: str = "hybrid",
                  client: Optional[OllamaClient] = None) -> Recommendation:
        query = f"{text} {' '.join(mapping.y_fields)} {mapping.x_field}"
        neighbors = self.retriever.search(query, profile, k=self.k, exclude_ids=exclude_ids)
        comp = {"structure": structure_scores(profile), "retrieval": retrieval_scores(neighbors),
                "text": text_scores(profile)}
        scores = {c: sum(self.weights[k] * comp[k][c] for k in comp) for c in CHARTS}
        ranked = sorted(CHARTS, key=lambda c: scores[c], reverse=True)
        chart = ranked[0]
        reasons = self._reasons(profile, neighbors)
        method = "hybrid"
        if profile.explicit_chart in CHARTS:
            chart = profile.explicit_chart
            reasons.insert(0, f"you asked for a {chart} chart")
            method = "explicit"
        elif profile.explicit_chart:
            reasons.insert(0, f"{profile.explicit_chart} charts are not supported (bar and line only) - "
                              f"showing a {chart} chart")
        if mode == "llm" and method != "explicit":
            llm_choice = self._ask_llm(mapping, profile, text, neighbors, client)
            if llm_choice:
                chart, why = llm_choice
                reasons.insert(0, f"LLM (with {len(neighbors)} retrieved examples): {why}")
                method = "llm-rag"
        confidence = scores[ranked[0]] - scores[ranked[1]] if chart == ranked[0] else 0.0
        alternatives = [c for c in CHARTS if c != chart]
        return Recommendation(chart, confidence, scores, comp, reasons, neighbors, method, alternatives)

    # --------------------------------------------------------------- helpers
    @staticmethod
    def _reasons(p: Profile, neighbors: Sequence[Neighbor]) -> List[str]:
        r = []
        if p.x_kind == "temporal":
            r.append(f"X axis is time ({p.n_points} periods) - trends over time read best as lines")
        elif p.x_kind == "categorical":
            r.append(f"X axis has {p.n_points} categories - categories are compared as bars")
        if neighbors:
            votes: Dict[str, int] = {}
            for n in neighbors:
                votes[n.example.chart_type] = votes.get(n.example.chart_type, 0) + 1
            vote_txt = ", ".join(f"{v} {c}" for c, v in sorted(votes.items(), key=lambda kv: -kv[1]))
            r.append(f"{len(neighbors)} most similar OGD charts: {vote_txt} "
                     f"(closest: \"{neighbors[0].example.summary(80)}\" -> {neighbors[0].example.chart_type})")
        return r

    @staticmethod
    def _ask_llm(mapping: AxisMapping, p: Profile, text: str, neighbors: Sequence[Neighbor],
                 client: Optional[OllamaClient]):
        client = client or OllamaClient()
        shots = [{"description": n.example.summary(200), "columns": n.example.table.columns[:8],
                  "x_axis": n.example.x_axis_label, "chart_type": n.example.chart_type} for n in neighbors]
        prompt = (
            "You choose the best chart type for a data table. Similar tables from the Open Government Data "
            "platform and the chart experts chose for them:\n" + json.dumps(shots, ensure_ascii=False, indent=1)
            + "\n\nNew data:\n" + json.dumps({
                "description": text[:600], "x_field": mapping.x_field, "x_kind": mapping.x_kind,
                "x_values": mapping.x_values[:12], "series": [s.name for s in mapping.series[:6]],
                "n_points": p.n_points}, ensure_ascii=False)
            + "\n\nAnswer with JSON {\"chart_type\": \"bar\" or \"line\", \"reason\": short sentence}.")
        schema = {"type": "object", "properties": {"chart_type": {"type": "string", "enum": list(CHARTS)},
                                                   "reason": {"type": "string"}}, "required": ["chart_type"]}
        try:
            ans = json.loads(client.chat_json([{"role": "user", "content": prompt}], schema))
        except (OllamaUnavailable, ValueError):
            return None
        chart = str(ans.get("chart_type", "")).lower().strip()
        if chart not in CHARTS:
            return None
        return chart, str(ans.get("reason", ""))[:200]
