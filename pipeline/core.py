"""End-to-end pipeline: text -> table (LLM) -> axes + chart type (RAG) -> spec.

    from pipeline import TextToChartPipeline
    spec = TextToChartPipeline().run("Wheat yield was 42% in 2010, 47% in 2011 ...")

Environment switches (all optional):

``USE_LLM``        ``1`` (default) to try Ollama for extraction, ``0`` for rules only
``RAG_MODE``       ``hybrid`` (default) or ``llm`` (LLM decides using retrieved examples)
``RAG_EMBEDDINGS`` ``tfidf`` (default), ``ollama`` or ``auto``
``LLM_PROVIDER``   ``ollama`` (default, local) or ``openai`` (hosted OpenAI-compatible API, e.g. Groq;
                   needs ``LLM_BASE_URL``, ``LLM_API_KEY``, ``LLM_MODEL``)
"""
from __future__ import annotations

import os
import time
from typing import Any, Dict, Optional

from .extract import Extraction, HybridExtractor
from .knowledge_base import build_profile, load_examples
from .ollama_client import OllamaClient, make_llm_client
from .profile import map_axes
from .recommender import Recommender
from .retrieval import Retriever
from .spec import build_spec, validate_spec
from .table import Table, normalize


class PipelineError(ValueError):
    pass


def _env_flag(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None else v.strip().lower() in ("1", "true", "yes", "on")


class TextToChartPipeline:
    def __init__(self, use_llm: Optional[bool] = None, rag_mode: Optional[str] = None,
                 embeddings: Optional[str] = None, client: Optional[OllamaClient] = None):
        self.use_llm = _env_flag("USE_LLM", True) if use_llm is None else use_llm
        self.rag_mode = (rag_mode or os.getenv("RAG_MODE", "hybrid")).lower()
        self.client = client or make_llm_client()
        examples = list(load_examples())
        retriever = Retriever(examples, encoder=embeddings, client=self.client)
        self.recommender = Recommender(examples, retriever)
        self.extractor = HybridExtractor(use_llm=self.use_llm, client=self.client)

    def run(self, text: str, chart_override: Optional[str] = None) -> Dict[str, Any]:
        t0 = time.perf_counter()
        try:
            extraction = self.extractor.extract(text)
        except ValueError as exc:
            raise PipelineError(f"could not extract a table from the text: {exc}") from exc
        spec = self.from_table(extraction.table, text, extraction, chart_override)
        spec["timing_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return spec

    def from_table(self, table: Any, text: str = "", extraction: Optional[Extraction] = None,
                   chart_override: Optional[str] = None) -> Dict[str, Any]:
        table = normalize(table) if not isinstance(table, Table) else table
        try:
            mapping = map_axes(table, text)
        except ValueError as exc:
            raise PipelineError(str(exc)) from exc
        profile = build_profile(mapping, text)
        rec = self.recommender.recommend(mapping, profile, text, mode=self.rag_mode, client=self.client)
        chart = rec.chart_type
        if chart_override in ("bar", "line"):
            chart = chart_override
        y_label = table.meta.get("y_label", "") if len(mapping.series) == 1 else ""
        if y_label.lower() in ("value", "") and mapping.series:
            y_label = mapping.series[0].name if len(mapping.series) == 1 else table.meta.get("y_label", "")
        x_label = table.meta.get("x_label", "") if mapping.orientation != "pivoted" else "Period"
        spec = build_spec(mapping, chart, title=table.title, y_label=y_label, x_label=x_label,
                          recommendation={**rec.to_dict(), "profile": profile.to_dict()},
                          extraction=(extraction.to_dict() if extraction else {"method": "table", "grounding": 1.0,
                                                                                "warnings": [], "table": table.to_dict()}))
        problems = validate_spec(spec)
        if problems:
            raise PipelineError("; ".join(problems))
        return spec
